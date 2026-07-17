"""Portable, human-owned snapshot of the assistant's durable preferences."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .config import ROOT_DIR
from .database import (
    all_knowledge_sources_with_chunks,
    all_memory_records,
    create_knowledge_source,
    get_interests,
    get_user_memory,
    import_memory_record,
    latest_feedback,
    record_feedback,
    set_interests,
    set_user_memory,
    watch_repository,
    watched_repositories,
)

MEMORY_DIR = ROOT_DIR / "memory"
MEMORY_FILE = MEMORY_DIR / "assistant_memory.json"


def export_memory() -> Path:
    """Export portable preferences without secrets, task transcripts, or API keys."""
    MEMORY_DIR.mkdir(exist_ok=True)
    records = all_memory_records()
    for record in records:
        record.pop("id", None)
        record.pop("vector_json", None)
    knowledge = all_knowledge_sources_with_chunks()
    for source in knowledge:
        for key in ("id", "content_hash", "status"):
            source.pop(key, None)
    payload = {
        "schema_version": 2,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "profile": {
            "interests": get_interests(),
            "memories": {"collaboration_preferences": get_user_memory("collaboration_preferences")},
            "feedback": latest_feedback(),
            "watched_repositories": watched_repositories(),
        },
        "structured_memory": records,
        "knowledge_sources": knowledge,
    }
    MEMORY_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return MEMORY_FILE


def import_memory() -> dict:
    """Merge a portable snapshot into the local profile. It never imports secrets or task logs."""
    payload = json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
    version = payload.get("schema_version")
    if version not in {1, 2}:
        raise ValueError("Unsupported portable memory schema")
    profile = payload["profile"]
    set_interests(profile["interests"])
    for category, content in profile.get("memories", {}).items():
        if content:
            set_user_memory(category, content)
    current_feedback = latest_feedback()
    for repository, sentiment in profile.get("feedback", {}).items():
        if current_feedback.get(repository) != sentiment:
            record_feedback(repository, sentiment)
    for repository in profile.get("watched_repositories", []):
        watch_repository(repository["full_name"], repository["url"], repository.get("note", ""))
    imported_records = 0
    imported_sources = 0
    if version == 2:
        for row in payload.get("structured_memory", []):
            import_memory_record(row)
            imported_records += 1
        for source in payload.get("knowledge_sources", []):
            chunks = [str(item) for item in source.get("chunks", []) if str(item).strip()]
            if chunks:
                create_knowledge_source(
                    str(source["sender_hash"]), str(source["filename"]), str(source.get("document_type", "document")),
                    "\n\n".join(chunks), chunks,
                )
                imported_sources += 1
    return {
        "watched_repositories": len(profile.get("watched_repositories", [])),
        "feedback_entries": len(profile.get("feedback", {})),
        "structured_memories": imported_records,
        "knowledge_sources": imported_sources,
    }
