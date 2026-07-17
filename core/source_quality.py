"""Transparent source-type heuristics and deterministic duplicate clustering."""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from urllib.parse import urlparse

from .adapters.web_search import WebSearchResult


ESTABLISHED_MEDIA = {
    "xinhuanet.com",
    "news.cn",
    "people.com.cn",
    "chinanews.com.cn",
    "cctv.com",
    "reuters.com",
    "apnews.com",
    "bbc.com",
    "bbc.co.uk",
}
PORTAL_OR_REPRINT = {
    "sina.com.cn",
    "qq.com",
    "163.com",
    "sohu.com",
}
AGGREGATORS = {
    "msn.cn",
    "msn.com",
    "news.google.com",
    "news.yahoo.com",
}


@dataclass(frozen=True)
class SourceAssessment:
    category: str
    label: str
    score: int
    reason: str


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").casefold().removeprefix("www.")


def _matches(host: str, domains: set[str]) -> bool:
    return any(host == domain or host.endswith(f".{domain}") for domain in domains)


def assess_source(url: str) -> SourceAssessment:
    """Classify source type; this is not a claim that the content is true."""
    host = _host(url)
    if host.endswith((".gov.cn", ".gov", ".edu.cn", ".ac.cn")):
        return SourceAssessment("first_party", "官方/第一方机构", 3, "域名属于政府、教育或科研机构类型")
    if _matches(host, ESTABLISHED_MEDIA):
        return SourceAssessment("established_media", "公开媒体", 2, "域名在透明维护的公开媒体列表中")
    if _matches(host, PORTAL_OR_REPRINT):
        return SourceAssessment("portal", "门户/转载平台", 1, "可能包含原创、转载或聚合内容，应核对原始出处")
    if _matches(host, AGGREGATORS):
        return SourceAssessment("aggregator", "聚合平台", 0, "主要提供聚合或中转，应优先追溯原始来源")
    return SourceAssessment("unrated", "未评级来源", 0, "未命中本地透明分类规则，需要人工核对")


def _normalized_title(title: str) -> str:
    base = re.split(r"\s[-_|]\s", title, maxsplit=1)[0]
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", base.casefold())


def _title_is_similar(left: str, right: str) -> bool:
    a, b = _normalized_title(left), _normalized_title(right)
    if not a or not b:
        return False
    ratio = SequenceMatcher(None, a, b).ratio()
    a_pairs = {a[index : index + 2] for index in range(max(0, len(a) - 1))}
    b_pairs = {b[index : index + 2] for index in range(max(0, len(b) - 1))}
    shared = len(a_pairs & b_pairs)
    containment = shared / max(1, min(len(a_pairs), len(b_pairs)))
    return ratio >= 0.62 or (shared >= 4 and containment >= 0.45)


def deduplicate_search_results(
    results: list[WebSearchResult],
) -> tuple[list[WebSearchResult], list[dict[str, object]]]:
    """Cluster near-duplicate headlines and keep the more direct source when possible."""
    selected: list[WebSearchResult] = []
    clusters: list[dict[str, object]] = []
    for candidate in results:
        match_index = next(
            (index for index, existing in enumerate(selected) if _title_is_similar(existing.title, candidate.title)),
            None,
        )
        if match_index is None:
            selected.append(candidate)
            clusters.append({"kept": candidate.title, "duplicates": []})
            continue
        current = selected[match_index]
        current_quality = assess_source(current.url).score
        candidate_quality = assess_source(candidate.url).score
        if candidate_quality > current_quality:
            clusters[match_index]["duplicates"].append(current.title)
            clusters[match_index]["kept"] = candidate.title
            selected[match_index] = candidate
        else:
            clusters[match_index]["duplicates"].append(candidate.title)
    duplicate_clusters = [cluster for cluster in clusters if cluster["duplicates"]]
    return selected, duplicate_clusters
