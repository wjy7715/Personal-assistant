"""Reusable, side-effect-scoped GitHub tools for Agent tasks."""

from __future__ import annotations

import json

from .database import watch_repository
from .github import health_assessment, repository_details, search_repositories


def search_github_repositories(query: str) -> str:
    """Return normalized public repository search results as JSON."""
    return json.dumps(search_repositories(query), ensure_ascii=False)


def inspect_github_repository(full_name: str) -> str:
    """Return repository facts and a deterministic health assessment as JSON."""
    repository = repository_details(full_name)
    return json.dumps({"repository": repository, "health": health_assessment(repository)}, ensure_ascii=False)


def follow_github_repository(full_name: str, note: str = "") -> str:
    """Save a repository to the local watch list after an explicit user request."""
    repository = repository_details(full_name)
    watch_repository(repository["full_name"], repository["url"], note)
    return f"已关注 {repository['full_name']}。"
