"""Deterministic GitHub repository comparisons based on public facts."""

from __future__ import annotations

import re

from .github import health_assessment, repository_details

REPOSITORY_PATTERN = re.compile(r"(?:https?://github\.com/)?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)")


def repository_names_from_text(text: str) -> list[str]:
    """Extract distinct owner/repository names from a natural-language comparison request."""
    names: list[str] = []
    for match in REPOSITORY_PATTERN.finditer(text):
        name = match.group(1).rstrip(".,;:!?，。；：！？")
        if name not in names:
            names.append(name)
    return names


def compare_repositories(first_full_name: str, second_full_name: str) -> dict:
    first = repository_details(first_full_name.strip().strip("/"))
    second = repository_details(second_full_name.strip().strip("/"))
    first_health = health_assessment(first)
    second_health = health_assessment(second)
    first_key = (first_health["score"], first["stars"])
    second_key = (second_health["score"], second["stars"])
    if first_key == second_key:
        recommendation = "两者公开健康信号相近；请按功能、许可证和你的实际场景决定。"
    else:
        winner, winner_health = (first, first_health) if first_key > second_key else (second, second_health)
        recommendation = f"若只依据公开维护信号，优先关注 {winner['full_name']}（健康分 {winner_health['score']}）。"
    return {
        "repositories": [
            {"repository": first, "health": first_health},
            {"repository": second, "health": second_health},
        ],
        "recommendation": recommendation,
    }
