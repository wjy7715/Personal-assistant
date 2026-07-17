from __future__ import annotations

from .database import (
    monitor_snapshot,
    mark_security_advisory_seen,
    publish_event,
    record_monitor_event,
    save_monitor_snapshot,
    watched_repositories,
)
from .github import latest_release, repository_details, repository_security_advisories

SECURITY_SEVERITIES = {"high", "critical"}


def _snapshot(full_name: str) -> dict:
    repository = repository_details(full_name)
    release = latest_release(full_name)
    return {
        "release_id": release["id"] if release else "",
        "release_tag": release["tag"] if release else "",
        "release_url": release["url"] if release else "",
        "release_published_at": release["published_at"] if release else "",
        "pushed_at": repository["pushed_at"],
    }


def check_repository(full_name: str) -> list[dict]:
    """Check one watched repository. The first check establishes a baseline without creating noise."""
    previous = monitor_snapshot(full_name)
    current = _snapshot(full_name)
    events: list[dict] = []

    if previous:
        if current["release_id"] and current["release_id"] != (previous["release_id"] or ""):
            title = f"发布了新版本 {current['release_tag']}"
            details = f"{full_name} 的最新 Release 已发布：{current['release_tag']}。"
            key = f"release:{full_name}:{current['release_id']}"
            if record_monitor_event(full_name, "release", title, details, key):
                publish_event("monitor", "release", "info", title, details, key, current["release_url"])
                events.append({"repository": full_name, "event_type": "release", "title": title, "details": details, "url": current["release_url"]})
        if current["pushed_at"] and current["pushed_at"] != (previous["pushed_at"] or ""):
            title = "仓库有新的代码活动"
            details = f"{full_name} 最近一次推送时间变为 {current['pushed_at'][:10]}。"
            key = f"activity:{full_name}:{current['pushed_at']}"
            if record_monitor_event(full_name, "activity", title, details, key):
                publish_event("monitor", "activity", "info", title, details, key)
                events.append({"repository": full_name, "event_type": "activity", "title": title, "details": details, "url": ""})

    for advisory in repository_security_advisories(full_name):
        if advisory["withdrawn_at"] or advisory["severity"] not in SECURITY_SEVERITIES:
            continue
        is_new = mark_security_advisory_seen(full_name, advisory["ghsa_id"])
        if not previous or not is_new:
            continue
        title = f"安全公告：{advisory['severity'].upper()} · {advisory['ghsa_id']}"
        details = f"{full_name} 发布了直接关联的安全公告：{advisory['summary']}"
        key = f"security:{full_name}:{advisory['ghsa_id']}"
        if record_monitor_event(full_name, "security", title, details, key, advisory["url"]):
            publish_event("monitor", "security", "critical", title, details, key, advisory["url"])
            events.append({"repository": full_name, "event_type": "security", "title": title, "details": details, "url": advisory["url"]})

    save_monitor_snapshot(full_name, current)
    return events


def check_watched_repositories() -> list[dict]:
    events: list[dict] = []
    for repository in watched_repositories():
        events.extend(check_repository(repository["full_name"]))
    return events
