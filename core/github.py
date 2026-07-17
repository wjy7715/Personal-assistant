from __future__ import annotations

from datetime import datetime, timezone

import httpx

from .config import GITHUB_TOKEN

API_URL = "https://api.github.com"


def _headers() -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    return headers


def _request(path: str, params: dict | None = None) -> dict:
    response = httpx.get(f"{API_URL}{path}", params=params, headers=_headers(), timeout=15)
    response.raise_for_status()
    return response.json()


def search_repositories(query: str, limit: int = 6, sort: str = "updated") -> list[dict]:
    data = _request("/search/repositories", {"q": query, "sort": sort, "order": "desc", "per_page": limit})
    return [_brief(item) for item in data.get("items", [])]


def repository_details(full_name: str) -> dict:
    return _brief(_request(f"/repos/{full_name}"))


def latest_release(full_name: str) -> dict | None:
    """Return the most recent published release, or None when the repository has none."""
    releases = _request(f"/repos/{full_name}/releases", {"per_page": 1})
    if not releases:
        return None
    release = releases[0]
    return {
        "id": str(release["id"]),
        "tag": release.get("tag_name") or "未命名版本",
        "url": release["html_url"],
        "published_at": release.get("published_at") or release.get("created_at") or "",
    }


def repository_security_advisories(full_name: str) -> list[dict]:
    """List published public advisories authored for this repository, not dependency alerts."""
    try:
        advisories = _request(f"/repos/{full_name}/security-advisories", {"state": "published", "per_page": 30})
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return []
        raise
    return [
        {
            "ghsa_id": advisory["ghsa_id"],
            "severity": (advisory.get("severity") or "unknown").lower(),
            "summary": advisory.get("summary") or "未提供摘要",
            "url": advisory.get("html_url") or "",
            "published_at": advisory.get("published_at") or "",
            "withdrawn_at": advisory.get("withdrawn_at"),
        }
        for advisory in advisories
    ]


def _brief(item: dict) -> dict:
    return {
        "full_name": item["full_name"],
        "url": item["html_url"],
        "description": item.get("description") or "暂无描述",
        "stars": item.get("stargazers_count", 0),
        "forks": item.get("forks_count", 0),
        "language": item.get("language") or "未标注",
        "license": (item.get("license") or {}).get("spdx_id") or "未标注",
        "updated_at": item.get("updated_at", ""),
        "pushed_at": item.get("pushed_at", ""),
        "created_at": item.get("created_at", ""),
        "open_issues": item.get("open_issues_count", 0),
        "topics": item.get("topics", []),
        "archived": item.get("archived", False),
    }


def health_assessment(repo: dict) -> dict:
    if repo["archived"]:
        return {"score": 15, "level": "不建议投入", "reason": "仓库已归档，通常不再维护。"}
    try:
        updated = datetime.fromisoformat(repo["updated_at"].replace("Z", "+00:00"))
        days = (datetime.now(timezone.utc) - updated).days
    except (ValueError, TypeError):
        days = 999
    score = 45
    if days <= 30:
        score += 30
    elif days <= 180:
        score += 18
    elif days <= 365:
        score += 5
    if repo["stars"] >= 1000:
        score += 15
    elif repo["stars"] >= 100:
        score += 8
    if repo["license"] not in {"未标注", "NOASSERTION"}:
        score += 10
    level = "值得尝试" if score >= 75 else "值得观望" if score >= 50 else "谨慎评估"
    return {"score": min(score, 100), "level": level, "reason": f"最近更新距今约 {days} 天，Star {repo['stars']}，许可证：{repo['license']}。"}
