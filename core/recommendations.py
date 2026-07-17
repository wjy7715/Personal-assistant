from __future__ import annotations

import json
import math
from datetime import date, datetime, timezone

from .database import (
    daily_recommendations,
    get_interests,
    latest_feedback,
    latest_feedback_details,
    recently_recommended,
    save_daily_recommendations,
)
from .github import health_assessment, search_repositories

SEARCH_QUERIES = {
    "AI Agent": "agent stars:>100 archived:false",
    "Python": "python stars:>100 archived:false",
    "自动化": "automation workflow stars:>50 archived:false",
    "个人效率": "productivity stars:>100 archived:false",
    "前端/全栈": "frontend full-stack stars:>100 archived:false",
    "后端": "backend api database stars:>100 archived:false",
}

INTEREST_KEYWORDS = {
    "AI Agent": ("agent", "llm", "rag", "mcp", "ai"),
    "Python": ("python",),
    "自动化": ("automation", "workflow", "browser", "scraping"),
    "个人效率": ("productivity", "knowledge", "note", "task", "self-hosted"),
    "前端/全栈": ("frontend", "react", "next.js", "full-stack", "web"),
    "后端": ("backend", "api", "database", "observability", "server"),
}


def _today() -> str:
    return date.today().isoformat()


def _active_interests(interests: str) -> dict[str, tuple[str, ...]]:
    profile = interests.lower()
    active = {
        name: keywords
        for name, keywords in INTEREST_KEYWORDS.items()
        if name.lower() in profile or any(keyword in profile for keyword in keywords)
    }
    return active or INTEREST_KEYWORDS


def _searches_for(interests: dict[str, tuple[str, ...]]) -> list[tuple[str, str]]:
    """Search each active direction, so saved interests change tomorrow's candidate pool."""
    searches = [(name, SEARCH_QUERIES[name]) for name in interests if name in SEARCH_QUERIES]
    return searches or list(SEARCH_QUERIES.items())


def _days_since(value: str) -> int:
    try:
        updated = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return max(0, (datetime.now(timezone.utc) - updated).days)
    except (ValueError, TypeError):
        return 999


def _feedback_affinity(
    repository: dict, interests: dict[str, tuple[str, ...]], feedback_details: list[dict]
) -> tuple[float, list[str]]:
    """Learn only broad topic overlap from liked projects; no opaque model profile."""
    candidate_text = " ".join(
        [repository["full_name"], repository["description"], repository["language"], *repository["topics"]]
    ).lower()
    candidate_topics = {
        name for name, words in interests.items() if any(word in candidate_text for word in words)
    }
    liked_topics: set[str] = set()
    for feedback in feedback_details:
        if feedback["sentiment"] != "liked" or not feedback["repository_json"]:
            continue
        liked = json.loads(feedback["repository_json"])
        liked_text = " ".join(
            [liked["full_name"], liked["description"], liked["language"], *liked["topics"]]
        ).lower()
        liked_topics.update(name for name, words in interests.items() if any(word in liked_text for word in words))
    shared = sorted(candidate_topics & liked_topics)
    return min(18.0, len(shared) * 6.0), shared


def _score(
    repository: dict, sources: set[str], interests: dict[str, tuple[str, ...]], feedback_details: list[dict]
) -> tuple[float, str]:
    searchable = " ".join(
        [repository["full_name"], repository["description"], repository["language"], *repository["topics"]]
    ).lower()
    matches = [name for name, words in interests.items() if any(word in searchable for word in words)]
    health = health_assessment(repository)
    # Keep each signal independently bounded.  The previous weights could add up
    # to more than 100, which made many unrelated repositories tie at 100.
    maintenance = health["score"] * 0.25
    community = min(12.0, math.log10(repository["stars"] + 1) * 2.5)
    freshness = max(0.0, 15.0 - min(_days_since(repository["updated_at"]), 180) / 12)
    relevance = min(30.0, len(matches) * 6.0 + len(sources) * 3.0)
    affinity, shared_topics = _feedback_affinity(repository, interests, feedback_details)
    affinity = min(18.0, affinity)
    score = round(maintenance + community + freshness + relevance + affinity, 1)
    labels = "、".join(matches or sorted(sources))
    source_labels = "、".join(sorted(sources))
    learned = f"；与你喜欢项目的 { '、'.join(shared_topics) } 方向相近" if shared_topics else ""
    rationale = (
        f"来自 {source_labels} 搜索方向；匹配你的 {labels} 兴趣{learned}；"
        f"评分构成：兴趣 {relevance:.1f}/30、维护 {maintenance:.1f}/25、"
        f"活跃 {freshness:.1f}/15、社区 {community:.1f}/12、偏好反馈 {affinity:.1f}/18"
    )
    return score, rationale


def _restore(rows: list[dict]) -> list[dict]:
    return [
        {
            "rank": row["rank"],
            "repository": json.loads(row["repository_json"]),
            "score": row["score"],
            "rationale": row["rationale"],
        }
        for row in rows
    ]


def get_daily_recommendations() -> list[dict]:
    """Return today's stable three-project recommendation snapshot, creating it once when absent."""
    today = _today()
    existing = daily_recommendations(today)
    # Old snapshots used a saturating score and are regenerated once after the
    # scoring upgrade. New snapshots remain stable for the rest of the day.
    if existing and all("评分构成：" in row["rationale"] for row in existing):
        return _restore(existing)

    interests = _active_interests(get_interests())
    feedback = latest_feedback()
    feedback_details = latest_feedback_details()
    excluded = {repository for repository, sentiment in feedback.items() if sentiment == "not_interested"} | recently_recommended()
    candidates: dict[str, dict] = {}

    for source, query in _searches_for(interests):
        for repository in search_repositories(query, limit=10):
            name = repository["full_name"]
            if name in excluded or repository["archived"]:
                continue
            candidate = candidates.setdefault(name, {"repository": repository, "sources": set()})
            candidate["sources"].add(source)

    ranked = []
    for candidate in candidates.values():
        score, rationale = _score(candidate["repository"], candidate["sources"], interests, feedback_details)
        ranked.append({**candidate, "score": score, "rationale": rationale})
    ranked.sort(key=lambda item: item["score"], reverse=True)

    # Prefer variety: the first pass selects from distinct search directions, then fills remaining slots by score.
    selected: list[dict] = []
    used_sources: set[str] = set()
    for candidate in ranked:
        if len(selected) == 3:
            break
        if candidate["sources"].isdisjoint(used_sources):
            selected.append(candidate)
            used_sources.update(candidate["sources"])
    for candidate in ranked:
        if len(selected) == 3:
            break
        if candidate not in selected:
            selected.append(candidate)

    snapshot = [
        {
            "rank": index,
            "repository": item["repository"],
            "score": item["score"],
            "rationale": item["rationale"],
            "repository_json": json.dumps(item["repository"], ensure_ascii=False),
        }
        for index, item in enumerate(selected, 1)
    ]
    save_daily_recommendations(today, snapshot)
    return [{key: value for key, value in item.items() if key != "repository_json"} for item in snapshot]
