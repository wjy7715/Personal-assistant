from __future__ import annotations

import sqlite3
import hashlib
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Iterator

from .config import DATABASE_PATH


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def initialise() -> None:
    with connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS preferences (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS watched_repositories (
                full_name TEXT PRIMARY KEY,
                url TEXT NOT NULL,
                note TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                repository TEXT NOT NULL,
                sentiment TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS daily_recommendations (
                recommended_on TEXT NOT NULL,
                rank INTEGER NOT NULL,
                repository TEXT NOT NULL,
                score REAL NOT NULL,
                rationale TEXT NOT NULL,
                repository_json TEXT NOT NULL,
                PRIMARY KEY (recommended_on, rank),
                UNIQUE (recommended_on, repository)
            );
            CREATE TABLE IF NOT EXISTS monitor_snapshots (
                repository TEXT PRIMARY KEY,
                release_id TEXT,
                release_tag TEXT,
                release_url TEXT,
                release_published_at TEXT,
                pushed_at TEXT,
                checked_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS monitor_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                repository TEXT NOT NULL,
                event_type TEXT NOT NULL,
                title TEXT NOT NULL,
                details TEXT NOT NULL,
                event_key TEXT NOT NULL UNIQUE,
                url TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS automation_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_name TEXT NOT NULL,
                status TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                details TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL,
                completed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS workflow_checkpoints (
                run_id INTEGER NOT NULL,
                step_name TEXT NOT NULL,
                status TEXT NOT NULL,
                state_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (run_id, step_name),
                FOREIGN KEY (run_id) REFERENCES automation_runs(id)
            );
            CREATE TABLE IF NOT EXISTS known_security_advisories (
                repository TEXT NOT NULL,
                ghsa_id TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                PRIMARY KEY (repository, ghsa_id)
            );
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_type TEXT NOT NULL,
                user_request TEXT NOT NULL,
                status TEXT NOT NULL,
                permission_level TEXT NOT NULL,
                result TEXT NOT NULL DEFAULT '',
                error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS task_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                details TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (task_id) REFERENCES tasks(id)
            );
            CREATE TABLE IF NOT EXISTS user_memories (
                category TEXT PRIMARY KEY,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS event_outbox (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL,
                event_type TEXT NOT NULL,
                severity TEXT NOT NULL,
                title TEXT NOT NULL,
                details TEXT NOT NULL,
                url TEXT NOT NULL DEFAULT '',
                dedup_key TEXT NOT NULL UNIQUE,
                delivery_status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                delivered_at TEXT
            );
            CREATE TABLE IF NOT EXISTS channel_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel TEXT NOT NULL,
                sender_fingerprint TEXT NOT NULL,
                event_type TEXT NOT NULL,
                outcome TEXT NOT NULL,
                task_id INTEGER,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS channel_authorizations (
                channel TEXT NOT NULL,
                sender_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (channel, sender_hash)
            );
            CREATE TABLE IF NOT EXISTS channel_message_receipts (
                channel TEXT NOT NULL,
                message_key TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (channel, message_key)
            );
            CREATE TABLE IF NOT EXISTS wechat_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                short_code TEXT NOT NULL UNIQUE,
                channel TEXT NOT NULL,
                sender_hash TEXT NOT NULL,
                message_key TEXT NOT NULL,
                request_text TEXT NOT NULL,
                status TEXT NOT NULL,
                task_id INTEGER,
                attempts INTEGER NOT NULL DEFAULT 1,
                last_error TEXT NOT NULL DEFAULT '',
                delivery_status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT,
                UNIQUE(channel, message_key)
            );
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                short_code TEXT NOT NULL UNIQUE,
                sender_hash TEXT NOT NULL,
                task_id INTEGER NOT NULL,
                confirmation_request_id INTEGER,
                content TEXT NOT NULL,
                remind_at TEXT NOT NULL,
                timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
                status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT '',
                next_attempt_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                delivered_at TEXT,
                FOREIGN KEY (task_id) REFERENCES tasks(id)
            );
            CREATE INDEX IF NOT EXISTS idx_reminders_due
                ON reminders(status, next_attempt_at, remind_at);
            CREATE TABLE IF NOT EXISTS wechat_upload_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                short_code TEXT NOT NULL UNIQUE,
                token_hash TEXT NOT NULL UNIQUE,
                sender_hash TEXT NOT NULL,
                purpose TEXT NOT NULL DEFAULT 'summary',
                status TEXT NOT NULL,
                filename TEXT NOT NULL DEFAULT '',
                task_id INTEGER,
                delivery_status TEXT NOT NULL DEFAULT 'pending',
                last_error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                completed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS knowledge_sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                short_code TEXT NOT NULL UNIQUE,
                sender_hash TEXT NOT NULL,
                filename TEXT NOT NULL,
                document_type TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(sender_hash, content_hash)
            );
            CREATE TABLE IF NOT EXISTS knowledge_chunks (
                source_id INTEGER NOT NULL,
                chunk_index INTEGER NOT NULL,
                content TEXT NOT NULL,
                vector_json TEXT NOT NULL DEFAULT '[]',
                PRIMARY KEY(source_id, chunk_index),
                FOREIGN KEY(source_id) REFERENCES knowledge_sources(id)
            );
            CREATE INDEX IF NOT EXISTS idx_knowledge_sources_owner
                ON knowledge_sources(sender_hash, status, updated_at);
            CREATE TABLE IF NOT EXISTS memory_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                short_code TEXT NOT NULL UNIQUE,
                sender_hash TEXT NOT NULL,
                category TEXT NOT NULL,
                content TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_ref TEXT NOT NULL DEFAULT '',
                version INTEGER NOT NULL DEFAULT 1,
                vector_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                confirmed_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_memory_records_owner
                ON memory_records(sender_hash, updated_at);
            CREATE TABLE IF NOT EXISTS memory_record_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                memory_id INTEGER NOT NULL,
                version INTEGER NOT NULL,
                category TEXT NOT NULL,
                content TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_ref TEXT NOT NULL DEFAULT '',
                changed_at TEXT NOT NULL,
                FOREIGN KEY(memory_id) REFERENCES memory_records(id)
            );
            CREATE TABLE IF NOT EXISTS life_monitors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                short_code TEXT NOT NULL UNIQUE,
                sender_hash TEXT NOT NULL,
                task_id INTEGER NOT NULL,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                config_json TEXT NOT NULL,
                interval_minutes INTEGER NOT NULL,
                status TEXT NOT NULL,
                last_fingerprint TEXT NOT NULL DEFAULT '',
                last_summary TEXT NOT NULL DEFAULT '',
                consecutive_failures INTEGER NOT NULL DEFAULT 0,
                last_checked_at TEXT,
                next_check_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(id)
            );
            CREATE INDEX IF NOT EXISTS idx_life_monitors_due ON life_monitors(status, next_check_at);
            CREATE TABLE IF NOT EXISTS life_monitor_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                monitor_id INTEGER NOT NULL,
                status TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                error TEXT NOT NULL DEFAULT '',
                changed INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY(monitor_id) REFERENCES life_monitors(id)
            );
            CREATE TABLE IF NOT EXISTS contacts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                short_code TEXT NOT NULL UNIQUE,
                sender_hash TEXT NOT NULL,
                name TEXT NOT NULL,
                relationship TEXT NOT NULL DEFAULT '',
                email TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                last_contact_at TEXT,
                follow_up_at TEXT,
                source_type TEXT NOT NULL,
                source_ref TEXT NOT NULL DEFAULT '',
                version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_contacts_owner ON contacts(sender_hash, updated_at);
            CREATE TABLE IF NOT EXISTS contact_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                contact_id INTEGER NOT NULL,
                version INTEGER NOT NULL,
                snapshot_json TEXT NOT NULL,
                changed_at TEXT NOT NULL,
                FOREIGN KEY(contact_id) REFERENCES contacts(id)
            );
            CREATE TABLE IF NOT EXISTS calendar_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                short_code TEXT NOT NULL UNIQUE,
                sender_hash TEXT NOT NULL,
                task_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                calendar_uid TEXT NOT NULL DEFAULT '',
                replaces_event_id INTEGER,
                sequence INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                download_token_hash TEXT UNIQUE,
                download_expires_at TEXT,
                ics_content BLOB,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                downloaded_at TEXT,
                FOREIGN KEY (task_id) REFERENCES tasks(id)
                ,FOREIGN KEY (replaces_event_id) REFERENCES calendar_events(id)
            );
            CREATE TABLE IF NOT EXISTS email_drafts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                short_code TEXT NOT NULL UNIQUE,
                sender_hash TEXT NOT NULL,
                task_id INTEGER NOT NULL UNIQUE,
                recipient TEXT NOT NULL,
                subject TEXT NOT NULL,
                body TEXT NOT NULL,
                status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT '',
                provider_message_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                sent_at TEXT,
                FOREIGN KEY (task_id) REFERENCES tasks(id)
            );
            CREATE TABLE IF NOT EXISTS inbox_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                short_code TEXT NOT NULL UNIQUE,
                sender_hash TEXT NOT NULL,
                source_task_id INTEGER NOT NULL,
                uid_hash TEXT NOT NULL,
                sender_name TEXT NOT NULL DEFAULT '',
                sender_address TEXT NOT NULL DEFAULT '',
                subject TEXT NOT NULL,
                sent_at TEXT NOT NULL DEFAULT '',
                snippet TEXT NOT NULL DEFAULT '',
                attachments TEXT NOT NULL DEFAULT '[]',
                signals TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(sender_hash, uid_hash),
                FOREIGN KEY (source_task_id) REFERENCES tasks(id)
            );
            CREATE TABLE IF NOT EXISTS coordination_steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                parent_task_id INTEGER NOT NULL,
                step_index INTEGER NOT NULL,
                worker_name TEXT NOT NULL,
                step_goal TEXT NOT NULL,
                depends_on TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL,
                child_task_id INTEGER,
                result_summary TEXT NOT NULL DEFAULT '',
                error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(parent_task_id, step_index),
                FOREIGN KEY (parent_task_id) REFERENCES tasks(id),
                FOREIGN KEY (child_task_id) REFERENCES tasks(id)
            );
            CREATE TABLE IF NOT EXISTS personal_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                short_code TEXT NOT NULL UNIQUE,
                sender_hash TEXT NOT NULL,
                capture_task_id INTEGER NOT NULL,
                source_type TEXT NOT NULL,
                source_task_id INTEGER,
                title TEXT NOT NULL,
                owner TEXT NOT NULL DEFAULT '',
                due_at TEXT,
                due_text TEXT NOT NULL DEFAULT '',
                priority TEXT NOT NULL,
                dependencies TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT,
                FOREIGN KEY (capture_task_id) REFERENCES tasks(id),
                FOREIGN KEY (source_task_id) REFERENCES tasks(id)
            );
            CREATE INDEX IF NOT EXISTS idx_personal_tasks_owner_status_due
                ON personal_tasks(sender_hash, status, due_at);
            CREATE TABLE IF NOT EXISTS personal_task_briefs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sender_hash TEXT NOT NULL,
                brief_date TEXT NOT NULL,
                status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 1,
                last_error TEXT NOT NULL DEFAULT '',
                next_attempt_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                delivered_at TEXT,
                UNIQUE(sender_hash, brief_date)
            );
            CREATE TABLE IF NOT EXISTS confirmation_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                action_kind TEXT NOT NULL,
                plan_json TEXT NOT NULL,
                confirmation_code TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                expires_at TEXT,
                confirmed_at TEXT,
                FOREIGN KEY (task_id) REFERENCES tasks(id)
            );
            CREATE TABLE IF NOT EXISTS adapter_executions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                adapter_id TEXT NOT NULL,
                action_kind TEXT NOT NULL,
                status TEXT NOT NULL,
                evidence_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (task_id) REFERENCES tasks(id)
            );
            CREATE TABLE IF NOT EXISTS acceptance_checks (
                check_key TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );
            """
        )
        if not conn.execute("SELECT 1 FROM preferences WHERE key='interests'").fetchone():
            conn.execute(
                "INSERT INTO preferences(key, value) VALUES (?, ?)",
                ("interests", "AI Agent、Python、自动化工具、个人效率、前端/全栈、后端"),
            )
        if not conn.execute("SELECT 1 FROM preferences WHERE key='memory_seeded'").fetchone():
            if not conn.execute("SELECT 1 FROM user_memories WHERE category='collaboration_preferences'").fetchone():
                now = datetime.now(timezone.utc).isoformat()
                conn.execute(
                    "INSERT INTO user_memories(category, content, created_at, updated_at) VALUES (?, ?, ?, ?)",
                    (
                        "collaboration_preferences",
                        "方案讨论保持简洁；编码前核对关键风险；实现与验证要严谨；只做有明确收益的重构；目标是少讨论、先做对、可验证、可持续维护。",
                        now,
                        now,
                    ),
                )
            conn.execute("INSERT INTO preferences(key, value) VALUES('memory_seeded', '1')")
        event_columns = {row["name"] for row in conn.execute("PRAGMA table_info(monitor_events)")}
        if "url" not in event_columns:
            conn.execute("ALTER TABLE monitor_events ADD COLUMN url TEXT NOT NULL DEFAULT ''")
        confirmation_columns = {row["name"] for row in conn.execute("PRAGMA table_info(confirmation_requests)")}
        if "expires_at" not in confirmation_columns:
            conn.execute("ALTER TABLE confirmation_requests ADD COLUMN expires_at TEXT")
            conn.execute("UPDATE confirmation_requests SET expires_at = created_at WHERE status = 'pending'")
        upload_columns = {row["name"] for row in conn.execute("PRAGMA table_info(wechat_upload_sessions)")}
        if upload_columns and "delivery_status" not in upload_columns:
            conn.execute("ALTER TABLE wechat_upload_sessions ADD COLUMN delivery_status TEXT NOT NULL DEFAULT 'pending'")
        if upload_columns and "purpose" not in upload_columns:
            conn.execute("ALTER TABLE wechat_upload_sessions ADD COLUMN purpose TEXT NOT NULL DEFAULT 'summary'")
        brief_columns = {row["name"] for row in conn.execute("PRAGMA table_info(personal_task_briefs)")}
        if brief_columns and "next_attempt_at" not in brief_columns:
            conn.execute("ALTER TABLE personal_task_briefs ADD COLUMN next_attempt_at TEXT")
        calendar_columns = {row["name"] for row in conn.execute("PRAGMA table_info(calendar_events)")}
        if calendar_columns and "calendar_uid" not in calendar_columns:
            conn.execute("ALTER TABLE calendar_events ADD COLUMN calendar_uid TEXT NOT NULL DEFAULT ''")
        if calendar_columns and "replaces_event_id" not in calendar_columns:
            conn.execute("ALTER TABLE calendar_events ADD COLUMN replaces_event_id INTEGER")
        if calendar_columns and "sequence" not in calendar_columns:
            conn.execute("ALTER TABLE calendar_events ADD COLUMN sequence INTEGER NOT NULL DEFAULT 0")
        chunk_columns = {row["name"] for row in conn.execute("PRAGMA table_info(knowledge_chunks)")}
        if chunk_columns and "vector_json" not in chunk_columns:
            conn.execute("ALTER TABLE knowledge_chunks ADD COLUMN vector_json TEXT NOT NULL DEFAULT '[]'")
        from .vector_index import dumps as vector_dumps
        for row in conn.execute("SELECT source_id, chunk_index, content FROM knowledge_chunks WHERE vector_json = '[]'"):
            conn.execute(
                "UPDATE knowledge_chunks SET vector_json = ? WHERE source_id = ? AND chunk_index = ?",
                (vector_dumps(row["content"]), row["source_id"], row["chunk_index"]),
            )


def get_interests() -> str:
    initialise()
    with connection() as conn:
        return conn.execute("SELECT value FROM preferences WHERE key='interests'").fetchone()["value"]


def set_interests(interests: str) -> None:
    initialise()
    with connection() as conn:
        conn.execute("INSERT OR REPLACE INTO preferences(key, value) VALUES('interests', ?)", (interests,))


def watch_repository(full_name: str, url: str, note: str = "") -> None:
    initialise()
    with connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO watched_repositories(full_name, url, note, created_at) VALUES (?, ?, ?, ?)",
            (full_name, url, note, datetime.now(timezone.utc).isoformat()),
        )


def watched_repositories() -> list[dict]:
    initialise()
    with connection() as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM watched_repositories ORDER BY created_at DESC")]


def unwatch_repository(full_name: str) -> None:
    initialise()
    with connection() as conn:
        conn.execute("DELETE FROM watched_repositories WHERE full_name = ?", (full_name,))
        conn.execute("DELETE FROM monitor_snapshots WHERE repository = ?", (full_name,))
        conn.execute("DELETE FROM known_security_advisories WHERE repository = ?", (full_name,))


def record_feedback(repository: str, sentiment: str) -> None:
    if sentiment not in {"liked", "not_interested", "seen"}:
        raise ValueError("Unsupported feedback sentiment")
    initialise()
    with connection() as conn:
        conn.execute(
            "INSERT INTO feedback(repository, sentiment, created_at) VALUES (?, ?, ?)",
            (repository, sentiment, datetime.now(timezone.utc).isoformat()),
        )


def latest_feedback() -> dict[str, str]:
    """Return the most recent feedback for each repository."""
    initialise()
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT repository, sentiment
            FROM feedback
            WHERE id IN (SELECT MAX(id) FROM feedback GROUP BY repository)
            """
        )
        return {row["repository"]: row["sentiment"] for row in rows}


def latest_feedback_details() -> list[dict]:
    """Return current feedback with the latest saved recommendation snapshot when available."""
    initialise()
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT feedback.repository, feedback.sentiment, daily_recommendations.repository_json
            FROM feedback
            LEFT JOIN daily_recommendations ON daily_recommendations.rowid = (
                SELECT rowid FROM daily_recommendations
                WHERE repository = feedback.repository
                ORDER BY recommended_on DESC LIMIT 1
            )
            WHERE feedback.id IN (SELECT MAX(id) FROM feedback GROUP BY repository)
            """
        )
        return [dict(row) for row in rows]


def clear_feedback() -> None:
    initialise()
    with connection() as conn:
        conn.execute("DELETE FROM feedback")


def feedback_summary() -> str:
    """Compact preference signal intended for the Agent prompt, not a full history dump."""
    feedback = latest_feedback()
    liked = [repo for repo, sentiment in feedback.items() if sentiment == "liked"]
    skipped = [repo for repo, sentiment in feedback.items() if sentiment == "not_interested"]
    parts = []
    if liked:
        parts.append(f"用户喜欢：{', '.join(liked[:8])}")
    if skipped:
        parts.append(f"用户不感兴趣：{', '.join(skipped[:8])}")
    return "；".join(parts) or "暂无项目反馈"


def daily_recommendations(recommended_on: str) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM daily_recommendations WHERE recommended_on = ? ORDER BY rank",
            (recommended_on,),
        )
        return [dict(row) for row in rows]


def recommendation_dates(limit: int = 30) -> list[str]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            "SELECT DISTINCT recommended_on FROM daily_recommendations ORDER BY recommended_on DESC LIMIT ?",
            (limit,),
        )
        return [row["recommended_on"] for row in rows]


def save_daily_recommendations(recommended_on: str, recommendations: list[dict]) -> None:
    """Replace a day's complete snapshot atomically to prevent partial recommendations."""
    initialise()
    with connection() as conn:
        conn.execute("DELETE FROM daily_recommendations WHERE recommended_on = ?", (recommended_on,))
        conn.executemany(
            """
            INSERT INTO daily_recommendations
                (recommended_on, rank, repository, score, rationale, repository_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    recommended_on,
                    item["rank"],
                    item["repository"]["full_name"],
                    item["score"],
                    item["rationale"],
                    item["repository_json"],
                )
                for item in recommendations
            ],
        )


def recently_recommended(days: int = 14) -> set[str]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT repository FROM daily_recommendations
            WHERE date(recommended_on) >= date('now', ?)
            """,
            (f"-{days} days",),
        )
        return {row["repository"] for row in rows}


def monitor_snapshot(repository: str) -> dict | None:
    initialise()
    with connection() as conn:
        row = conn.execute("SELECT * FROM monitor_snapshots WHERE repository = ?", (repository,)).fetchone()
        return dict(row) if row else None


def save_monitor_snapshot(repository: str, snapshot: dict) -> None:
    initialise()
    with connection() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO monitor_snapshots
                (repository, release_id, release_tag, release_url, release_published_at, pushed_at, checked_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                repository,
                snapshot["release_id"],
                snapshot["release_tag"],
                snapshot["release_url"],
                snapshot["release_published_at"],
                snapshot["pushed_at"],
                datetime.now(timezone.utc).isoformat(),
            ),
        )


def record_monitor_event(repository: str, event_type: str, title: str, details: str, event_key: str, url: str = "") -> bool:
    """Record an event once. Returns False if this exact event was already seen."""
    initialise()
    with connection() as conn:
        result = conn.execute(
            """
            INSERT OR IGNORE INTO monitor_events(repository, event_type, title, details, event_key, url, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (repository, event_type, title, details, event_key, url, datetime.now(timezone.utc).isoformat()),
        )
        return result.rowcount > 0


def monitor_events(limit: int = 30) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute("SELECT * FROM monitor_events ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]


def publish_event(
    source: str,
    event_type: str,
    severity: str,
    title: str,
    details: str,
    dedup_key: str,
    url: str = "",
    refresh_pending: bool = False,
) -> bool:
    """Put an event in the local outbox once for future delivery adapters."""
    if severity not in {"info", "warning", "critical"}:
        raise ValueError("Unsupported event severity")
    initialise()
    with connection() as conn:
        if refresh_pending:
            result = conn.execute(
                """
                INSERT INTO event_outbox
                    (source, event_type, severity, title, details, url, dedup_key, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(dedup_key) DO UPDATE SET
                    title = excluded.title, details = excluded.details, url = excluded.url
                WHERE event_outbox.delivery_status = 'pending'
                """,
                (source, event_type, severity, title, details, url, dedup_key, datetime.now(timezone.utc).isoformat()),
            )
            return result.rowcount > 0
        result = conn.execute(
            """
            INSERT OR IGNORE INTO event_outbox
                (source, event_type, severity, title, details, url, dedup_key, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (source, event_type, severity, title, details, url, dedup_key, datetime.now(timezone.utc).isoformat()),
        )
        return result.rowcount > 0


def pending_events(limit: int = 30) -> list[dict]:
    """Return undelivered local events. A WeChat adapter can consume this later."""
    initialise()
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM event_outbox WHERE delivery_status = 'pending' ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        return [dict(row) for row in rows]


def recent_outbox_events(limit: int = 30) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute("SELECT * FROM event_outbox ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]


def acknowledge_event(event_id: int) -> bool:
    """Stop local preview and future delivery for an event the user explicitly read."""
    initialise()
    with connection() as conn:
        result = conn.execute(
            "UPDATE event_outbox SET delivery_status = 'acknowledged' WHERE id = ? AND delivery_status = 'pending'",
            (event_id,),
        )
        return result.rowcount > 0


def acknowledged_events(limit: int = 10) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM event_outbox WHERE delivery_status = 'acknowledged' ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        return [dict(row) for row in rows]


def record_channel_audit(
    channel: str, sender_fingerprint: str, event_type: str, outcome: str, task_id: int | None = None
) -> None:
    """Store channel metadata only. Message text is intentionally never audited here."""
    initialise()
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO channel_audit(channel, sender_fingerprint, event_type, outcome, task_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (channel, sender_fingerprint, event_type, outcome, task_id, datetime.now(timezone.utc).isoformat()),
        )


def recent_channel_audits(limit: int = 20) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute("SELECT * FROM channel_audit ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]


def _channel_sender_hash(sender_id: str) -> str:
    """Return a stable identifier without retaining a raw external account id."""
    return hashlib.sha256(sender_id.encode("utf-8")).hexdigest()


def authorize_channel_sender(channel: str, sender_id: str) -> None:
    """Persist only a hash for a sender explicitly paired to a channel."""
    initialise()
    with connection() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO channel_authorizations(channel, sender_hash, created_at)
            VALUES (?, ?, ?)
            """,
            (channel, _channel_sender_hash(sender_id), datetime.now(timezone.utc).isoformat()),
        )


def is_channel_sender_authorized(channel: str, sender_id: str) -> bool:
    initialise()
    with connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM channel_authorizations WHERE channel = ? AND sender_hash = ?",
            (channel, _channel_sender_hash(sender_id)),
        ).fetchone()
    return row is not None


def count_recent_channel_events(channel: str, sender_fingerprint: str, since: datetime) -> int:
    """Count metadata events for a small per-sender callback rate limit."""
    initialise()
    with connection() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS total FROM channel_audit
            WHERE channel = ? AND sender_fingerprint = ? AND created_at >= ?
            """,
            (channel, sender_fingerprint, since.astimezone(timezone.utc).isoformat()),
        ).fetchone()
    return int(row["total"])


def reserve_channel_message(channel: str, message_key: str) -> bool:
    """Atomically accept one inbound platform message, rejecting delivery retries."""
    initialise()
    with connection() as conn:
        result = conn.execute(
            """
            INSERT OR IGNORE INTO channel_message_receipts(channel, message_key, created_at)
            VALUES (?, ?, ?)
            """,
            (channel, message_key, datetime.now(timezone.utc).isoformat()),
        )
    return result.rowcount > 0


def start_automation_run(job_name: str) -> int:
    initialise()
    with connection() as conn:
        result = conn.execute(
            "INSERT INTO automation_runs(job_name, status, started_at) VALUES (?, ?, ?)",
            (job_name, "running", datetime.now(timezone.utc).isoformat()),
        )
        return int(result.lastrowid)


def start_or_resume_automation_run(job_name: str) -> tuple[int, bool]:
    """Reuse an interrupted run so its completed workflow steps are not repeated."""
    initialise()
    with connection() as conn:
        row = conn.execute(
            "SELECT id FROM automation_runs WHERE job_name = ? AND status = 'running' ORDER BY id DESC LIMIT 1",
            (job_name,),
        ).fetchone()
        if row:
            return int(row["id"]), True
    return start_automation_run(job_name), False


def save_workflow_checkpoint(run_id: int, step_name: str, status: str, state_json: str) -> None:
    if status not in {"running", "completed", "failed"}:
        raise ValueError("Unsupported checkpoint status")
    initialise()
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO workflow_checkpoints(run_id, step_name, status, state_json, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(run_id, step_name) DO UPDATE SET
                status = excluded.status,
                state_json = excluded.state_json,
                updated_at = excluded.updated_at
            """,
            (run_id, step_name, status, state_json, datetime.now(timezone.utc).isoformat()),
        )


def workflow_checkpoints(run_id: int) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM workflow_checkpoints WHERE run_id = ? ORDER BY rowid",
            (run_id,),
        )
        return [dict(row) for row in rows]


def finish_automation_run(run_id: int, status: str, summary: str, details: str = "") -> None:
    if status not in {"success", "failed"}:
        raise ValueError("Unsupported automation run status")
    initialise()
    with connection() as conn:
        conn.execute(
            """
            UPDATE automation_runs
            SET status = ?, summary = ?, details = ?, completed_at = ?
            WHERE id = ?
            """,
            (status, summary, details, datetime.now(timezone.utc).isoformat(), run_id),
        )


def recent_automation_runs(limit: int = 10) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute("SELECT * FROM automation_runs ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]


def mark_security_advisory_seen(repository: str, ghsa_id: str) -> bool:
    """Return True only for an advisory not previously observed for this watched repository."""
    initialise()
    with connection() as conn:
        result = conn.execute(
            "INSERT OR IGNORE INTO known_security_advisories(repository, ghsa_id, first_seen_at) VALUES (?, ?, ?)",
            (repository, ghsa_id, datetime.now(timezone.utc).isoformat()),
        )
        return result.rowcount > 0


def _base36(value: int) -> str:
    alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    digits = ""
    current = value
    while current:
        current, remainder = divmod(current, 36)
        digits = alphabet[remainder] + digits
    return digits or "0"


def create_wechat_job(channel: str, sender_id: str, message_key: str, request_text: str) -> dict:
    """Create a durable channel ticket; request text is task data, never channel audit data."""
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    stable_key = message_key or hashlib.sha256(f"{sender_id}\x00{request_text}\x00{now}".encode()).hexdigest()
    with connection() as conn:
        existing = conn.execute(
            "SELECT * FROM wechat_jobs WHERE channel = ? AND message_key = ?", (channel, stable_key)
        ).fetchone()
        if existing:
            return dict(existing)
        result = conn.execute(
            """
            INSERT INTO wechat_jobs(
                short_code, channel, sender_hash, message_key, request_text, status, created_at, updated_at
            ) VALUES ('', ?, ?, ?, ?, 'queued', ?, ?)
            """,
            (channel, _channel_sender_hash(sender_id), stable_key, request_text, now, now),
        )
        job_id = int(result.lastrowid)
        short_code = f"W{_base36(job_id).rjust(4, '0')}"
        conn.execute("UPDATE wechat_jobs SET short_code = ? WHERE id = ?", (short_code, job_id))
        row = conn.execute("SELECT * FROM wechat_jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row)


def wechat_job_by_code(short_code: str, sender_id: str | None = None) -> dict | None:
    initialise()
    normalized = short_code.strip().upper()
    with connection() as conn:
        if sender_id:
            row = conn.execute(
                "SELECT * FROM wechat_jobs WHERE short_code = ? AND sender_hash = ?",
                (normalized, _channel_sender_hash(sender_id)),
            ).fetchone()
        else:
            row = conn.execute("SELECT * FROM wechat_jobs WHERE short_code = ?", (normalized,)).fetchone()
        return dict(row) if row else None


def recent_wechat_jobs(sender_id: str, limit: int = 5) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM wechat_jobs WHERE sender_hash = ? ORDER BY id DESC LIMIT ?",
            (_channel_sender_hash(sender_id), limit),
        ).fetchall()
        return [dict(row) for row in rows]


def latest_completed_wechat_task(sender_id: str) -> dict | None:
    """Return only this channel owner's latest completed Agent task."""
    initialise()
    with connection() as conn:
        row = conn.execute(
            """SELECT t.* FROM wechat_jobs w JOIN tasks t ON t.id = w.task_id
               WHERE w.sender_hash = ? AND w.status = 'completed' AND t.status = 'completed'
               ORDER BY w.id DESC LIMIT 1""",
            (_channel_sender_hash(sender_id),),
        ).fetchone()
        return dict(row) if row else None


def recent_wechat_jobs_all(limit: int = 20) -> list[dict]:
    """Return operational state only; omit sender identity, message key, and request body."""
    initialise()
    with connection() as conn:
        rows = conn.execute(
            """SELECT short_code, status, task_id, attempts, delivery_status, created_at, updated_at, completed_at
               FROM wechat_jobs ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]


def mark_wechat_job_running(short_code: str) -> bool:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        result = conn.execute(
            "UPDATE wechat_jobs SET status = 'running', updated_at = ? WHERE short_code = ? AND status = 'queued'",
            (now, short_code.upper()),
        )
        return result.rowcount == 1


def complete_wechat_job(short_code: str, task_id: int | None) -> None:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        conn.execute(
            """UPDATE wechat_jobs SET status = 'completed', task_id = ?, last_error = '',
               updated_at = ?, completed_at = ? WHERE short_code = ?""",
            (task_id, now, now, short_code.upper()),
        )


def fail_wechat_job(short_code: str, error_text: str, task_id: int | None = None) -> None:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        conn.execute(
            """UPDATE wechat_jobs SET status = 'failed', task_id = COALESCE(?, task_id), last_error = ?,
               updated_at = ?, completed_at = ? WHERE short_code = ?""",
            (task_id, error_text[:500], now, now, short_code.upper()),
        )


def set_wechat_job_delivery(short_code: str, status: str) -> None:
    if status not in {"pending", "delivered", "failed", "not_configured"}:
        raise ValueError("Unsupported WeChat delivery status")
    initialise()
    with connection() as conn:
        conn.execute(
            "UPDATE wechat_jobs SET delivery_status = ?, updated_at = ? WHERE short_code = ?",
            (status, datetime.now(timezone.utc).isoformat(), short_code.upper()),
        )


def request_wechat_job_cancel(short_code: str, sender_id: str) -> str:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM wechat_jobs WHERE short_code = ? AND sender_hash = ?",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        if row is None:
            return "not_found"
        status = str(row["status"])
        if status == "queued":
            conn.execute(
                "UPDATE wechat_jobs SET status = 'cancelled', updated_at = ?, completed_at = ? WHERE id = ?",
                (now, now, row["id"]),
            )
            return "cancelled"
        if status == "running":
            conn.execute(
                "UPDATE wechat_jobs SET status = 'cancellation_requested', updated_at = ? WHERE id = ?",
                (now, row["id"]),
            )
            return "cancellation_requested"
        return status


def finalize_wechat_job_cancellation(short_code: str) -> None:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        conn.execute(
            """UPDATE wechat_jobs SET status = 'cancelled', updated_at = ?, completed_at = ?
               WHERE short_code = ? AND status = 'cancellation_requested'""",
            (now, now, short_code.upper()),
        )


def queue_wechat_job_retry(short_code: str, sender_id: str) -> dict | None:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM wechat_jobs WHERE short_code = ? AND sender_hash = ?",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        if row is None or str(row["status"]) != "failed":
            return None
        conn.execute(
            """UPDATE wechat_jobs SET status = 'queued', attempts = attempts + 1, last_error = '',
               delivery_status = 'pending', updated_at = ?, completed_at = NULL WHERE id = ?""",
            (now, row["id"]),
        )
        updated = conn.execute("SELECT * FROM wechat_jobs WHERE id = ?", (row["id"],)).fetchone()
        return dict(updated)


def create_reminder_draft(sender_id: str, task_id: int, content: str, remind_at: str, timezone_name: str) -> dict:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        result = conn.execute(
            """INSERT INTO reminders(
                   short_code, sender_hash, task_id, content, remind_at, timezone, status,
                   next_attempt_at, created_at, updated_at
               ) VALUES ('', ?, ?, ?, ?, ?, 'draft', ?, ?, ?)""",
            (_channel_sender_hash(sender_id), task_id, content.strip(), remind_at, timezone_name, remind_at, now, now),
        )
        reminder_id = int(result.lastrowid)
        short_code = f"R{_base36(reminder_id).rjust(4, '0')}"
        conn.execute("UPDATE reminders SET short_code = ? WHERE id = ?", (short_code, reminder_id))
        row = conn.execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,)).fetchone()
        return dict(row)


def attach_reminder_confirmation(reminder_id: int, confirmation_request_id: int) -> None:
    initialise()
    with connection() as conn:
        conn.execute(
            "UPDATE reminders SET confirmation_request_id = ?, updated_at = ? WHERE id = ? AND status = 'draft'",
            (confirmation_request_id, datetime.now(timezone.utc).isoformat(), reminder_id),
        )


def reminder_by_code(short_code: str, sender_id: str | None = None) -> dict | None:
    initialise()
    normalized = short_code.strip().upper()
    with connection() as conn:
        if sender_id:
            row = conn.execute(
                "SELECT * FROM reminders WHERE short_code = ? AND sender_hash = ?",
                (normalized, _channel_sender_hash(sender_id)),
            ).fetchone()
        else:
            row = conn.execute("SELECT * FROM reminders WHERE short_code = ?", (normalized,)).fetchone()
        return dict(row) if row else None


def reminder_by_task(task_id: int) -> dict | None:
    initialise()
    with connection() as conn:
        row = conn.execute("SELECT * FROM reminders WHERE task_id = ? ORDER BY id DESC LIMIT 1", (task_id,)).fetchone()
        return dict(row) if row else None


def reminder_task_belongs_to_sender(task_id: int, sender_id: str) -> bool:
    reminder = reminder_by_task(task_id)
    return bool(reminder and reminder["sender_hash"] == _channel_sender_hash(sender_id))


def recent_reminders(sender_id: str, limit: int = 10) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM reminders WHERE sender_hash = ? ORDER BY id DESC LIMIT ?",
            (_channel_sender_hash(sender_id), limit),
        ).fetchall()
        return [dict(row) for row in rows]


def recent_reminders_all(limit: int = 20) -> list[dict]:
    """Return reminder operations without exposing the channel identity hash."""
    initialise()
    with connection() as conn:
        rows = conn.execute(
            """SELECT short_code, task_id, content, remind_at, timezone, status, attempts,
                      last_error, created_at, updated_at, delivered_at
               FROM reminders ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]


def schedule_reminder_for_task(task_id: int) -> dict:
    """Activate exactly one confirmed draft; repeated calls cannot duplicate it."""
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        result = conn.execute(
            """UPDATE reminders SET status = 'scheduled', next_attempt_at = remind_at,
                      last_error = '', updated_at = ?
               WHERE task_id = ? AND status = 'draft'""",
            (now, task_id),
        )
        if result.rowcount != 1:
            raise ValueError("Reminder draft is missing or no longer schedulable")
        row = conn.execute("SELECT * FROM reminders WHERE task_id = ?", (task_id,)).fetchone()
        return dict(row)


def update_scheduled_reminder(short_code: str, content: str, remind_at: str) -> dict:
    """Apply a confirmed edit without changing ownership or creating another reminder."""
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        result = conn.execute(
            """UPDATE reminders SET content = ?, remind_at = ?, status = 'scheduled', attempts = 0,
                      last_error = '', next_attempt_at = ?, delivered_at = NULL, updated_at = ?
               WHERE short_code = ? AND status IN ('scheduled', 'retrying', 'failed')""",
            (content.strip(), remind_at, remind_at, now, short_code.upper()),
        )
        if result.rowcount != 1:
            raise ValueError("Reminder is missing or no longer editable")
        row = conn.execute("SELECT * FROM reminders WHERE short_code = ?", (short_code.upper(),)).fetchone()
        return dict(row)


def cancel_reminder(short_code: str, sender_id: str) -> str:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM reminders WHERE short_code = ? AND sender_hash = ?",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        if row is None:
            return "not_found"
        if row["status"] not in {"draft", "scheduled", "retrying", "failed"}:
            return str(row["status"])
        conn.execute(
            "UPDATE reminders SET status = 'cancelled', updated_at = ? WHERE id = ?",
            (now, row["id"]),
        )
        return "cancelled"


def retry_reminder(short_code: str, sender_id: str) -> dict | None:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM reminders WHERE short_code = ? AND sender_hash = ? AND status = 'failed'",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        if row is None:
            return None
        conn.execute(
            """UPDATE reminders SET status = 'scheduled', attempts = 0, last_error = '',
                      next_attempt_at = ?, updated_at = ? WHERE id = ?""",
            (now, now, row["id"]),
        )
        updated = conn.execute("SELECT * FROM reminders WHERE id = ?", (row["id"],)).fetchone()
        return dict(updated)


def claim_due_reminders(now_value: str, limit: int = 10) -> list[dict]:
    """Atomically claim due work so concurrent workers cannot double-send it."""
    initialise()
    claimed: list[dict] = []
    with connection() as conn:
        rows = conn.execute(
            """SELECT * FROM reminders
               WHERE status IN ('scheduled', 'retrying')
                 AND remind_at <= ? AND COALESCE(next_attempt_at, remind_at) <= ?
               ORDER BY remind_at, id LIMIT ?""",
            (now_value, now_value, limit),
        ).fetchall()
        for row in rows:
            result = conn.execute(
                """UPDATE reminders SET status = 'delivering', attempts = attempts + 1, updated_at = ?
                   WHERE id = ? AND status IN ('scheduled', 'retrying')""",
                (now_value, row["id"]),
            )
            if result.rowcount == 1:
                current = conn.execute("SELECT * FROM reminders WHERE id = ?", (row["id"],)).fetchone()
                claimed.append(dict(current))
    return claimed


def complete_reminder_delivery(reminder_id: int) -> None:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        conn.execute(
            """UPDATE reminders SET status = 'delivered', last_error = '', delivered_at = ?,
                      updated_at = ? WHERE id = ? AND status = 'delivering'""",
            (now, now, reminder_id),
        )


def fail_reminder_delivery(reminder_id: int, error_text: str, max_attempts: int = 3) -> dict | None:
    initialise()
    now_dt = datetime.now(timezone.utc)
    with connection() as conn:
        row = conn.execute("SELECT * FROM reminders WHERE id = ? AND status = 'delivering'", (reminder_id,)).fetchone()
        if row is None:
            return None
        attempts = int(row["attempts"])
        if attempts >= max_attempts:
            status = "failed"
            next_attempt = None
        else:
            status = "retrying"
            next_attempt = (now_dt + timedelta(seconds=30 * attempts)).isoformat()
        conn.execute(
            """UPDATE reminders SET status = ?, last_error = ?, next_attempt_at = ?, updated_at = ?
               WHERE id = ? AND status = 'delivering'""",
            (status, error_text[:500], next_attempt, now_dt.isoformat(), reminder_id),
        )
        updated = conn.execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,)).fetchone()
        return dict(updated)


def recover_stale_reminder_deliveries(before_value: str) -> int:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        result = conn.execute(
            """UPDATE reminders SET status = 'retrying', next_attempt_at = ?,
                      last_error = 'Worker stopped during delivery; recovered for retry', updated_at = ?
               WHERE status = 'delivering' AND updated_at < ?""",
            (now, now, before_value),
        )
        return result.rowcount


def create_wechat_upload_session(sender_id: str, token_hash: str, expires_at: str, purpose: str = "summary") -> dict:
    if purpose not in {"summary", "knowledge"}:
        raise ValueError("Unsupported upload purpose")
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        result = conn.execute(
            """INSERT INTO wechat_upload_sessions(
                   short_code, token_hash, sender_hash, purpose, status, created_at, expires_at
               ) VALUES ('', ?, ?, ?, 'pending', ?, ?)""",
            (token_hash, _channel_sender_hash(sender_id), purpose, now, expires_at),
        )
        session_id = int(result.lastrowid)
        short_code = f"F{_base36(session_id).rjust(4, '0')}"
        conn.execute("UPDATE wechat_upload_sessions SET short_code = ? WHERE id = ?", (short_code, session_id))
        row = conn.execute("SELECT * FROM wechat_upload_sessions WHERE id = ?", (session_id,)).fetchone()
        return dict(row)


def claim_wechat_upload_session(token_hash: str, filename: str) -> dict | None:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        conn.execute(
            "UPDATE wechat_upload_sessions SET status = 'expired' WHERE status = 'pending' AND expires_at <= ?",
            (now,),
        )
        result = conn.execute(
            """UPDATE wechat_upload_sessions SET status = 'processing', filename = ?
               WHERE token_hash = ? AND status = 'pending' AND expires_at > ?""",
            (filename, token_hash, now),
        )
        if result.rowcount != 1:
            return None
        row = conn.execute("SELECT * FROM wechat_upload_sessions WHERE token_hash = ?", (token_hash,)).fetchone()
        return dict(row)


def complete_wechat_upload_session(session_id: int, task_id: int) -> None:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        conn.execute(
            """UPDATE wechat_upload_sessions SET status = 'completed', task_id = ?, last_error = '', completed_at = ?
               WHERE id = ? AND status = 'processing'""",
            (task_id, now, session_id),
        )


def fail_wechat_upload_session(session_id: int, error_text: str) -> None:
    initialise()
    with connection() as conn:
        conn.execute(
            """UPDATE wechat_upload_sessions SET status = 'failed', last_error = ?, completed_at = ?
               WHERE id = ? AND status = 'processing'""",
            (error_text[:500], datetime.now(timezone.utc).isoformat(), session_id),
        )


def set_wechat_upload_delivery(session_id: int, status: str, error_text: str = "") -> None:
    if status not in {"pending", "delivered", "failed", "not_configured"}:
        raise ValueError("Unsupported upload delivery status")
    initialise()
    with connection() as conn:
        conn.execute(
            "UPDATE wechat_upload_sessions SET delivery_status = ?, last_error = CASE WHEN ? = '' THEN last_error ELSE ? END WHERE id = ?",
            (status, error_text, error_text[:500], session_id),
        )


def wechat_upload_session_by_code(short_code: str, sender_id: str) -> dict | None:
    initialise()
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM wechat_upload_sessions WHERE short_code = ? AND sender_hash = ?",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        return dict(row) if row else None


def recent_wechat_upload_sessions_all(limit: int = 20) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            """SELECT short_code, purpose, status, filename, task_id, delivery_status, last_error, created_at, expires_at, completed_at
               FROM wechat_upload_sessions ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]


def sender_storage_hash(sender_id: str) -> str:
    """Expose the existing one-way owner identifier for cross-module authorization checks."""
    return _channel_sender_hash(sender_id)


def create_knowledge_source(
    sender_hash: str, filename: str, document_type: str, content: str, chunks: list[str]
) -> dict:
    initialise()
    if not sender_hash or not filename or not content.strip() or not chunks:
        raise ValueError("Knowledge source requires owner, filename, content and chunks")
    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        existing = conn.execute(
            "SELECT * FROM knowledge_sources WHERE sender_hash = ? AND content_hash = ?",
            (sender_hash, content_hash),
        ).fetchone()
        if existing:
            source_id = int(existing["id"])
            conn.execute(
                "UPDATE knowledge_sources SET filename = ?, document_type = ?, status = 'active', updated_at = ? WHERE id = ?",
                (filename, document_type, now, source_id),
            )
            conn.execute("DELETE FROM knowledge_chunks WHERE source_id = ?", (source_id,))
        else:
            result = conn.execute(
                """INSERT INTO knowledge_sources(
                       short_code, sender_hash, filename, document_type, content_hash, status, created_at, updated_at
                   ) VALUES ('', ?, ?, ?, ?, 'active', ?, ?)""",
                (sender_hash, filename, document_type, content_hash, now, now),
            )
            source_id = int(result.lastrowid)
            short_code = f"K{_base36(source_id).rjust(4, '0')}"
            conn.execute("UPDATE knowledge_sources SET short_code = ? WHERE id = ?", (short_code, source_id))
        from .vector_index import dumps
        conn.executemany(
            "INSERT INTO knowledge_chunks(source_id, chunk_index, content, vector_json) VALUES (?, ?, ?, ?)",
            [(source_id, index, chunk, dumps(chunk)) for index, chunk in enumerate(chunks)],
        )
        row = conn.execute("SELECT * FROM knowledge_sources WHERE id = ?", (source_id,)).fetchone()
        return dict(row)


def knowledge_sources_for_sender(sender_id: str, limit: int = 20) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            """SELECT short_code, filename, document_type, status, created_at, updated_at
               FROM knowledge_sources WHERE sender_hash = ? AND status = 'active'
               ORDER BY updated_at DESC LIMIT ?""",
            (_channel_sender_hash(sender_id), limit),
        ).fetchall()
        return [dict(row) for row in rows]


def knowledge_chunks_for_sender(sender_id: str) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            """SELECT s.short_code, s.filename, s.document_type, c.chunk_index, c.content, c.vector_json
               FROM knowledge_sources s JOIN knowledge_chunks c ON c.source_id = s.id
               WHERE s.sender_hash = ? AND s.status = 'active'
               ORDER BY s.updated_at DESC, c.chunk_index""",
            (_channel_sender_hash(sender_id),),
        ).fetchall()
        return [dict(row) for row in rows]


def create_memory_record(sender_id: str, category: str, content: str, source_type: str, source_ref: str = "") -> dict:
    if category not in {"fact", "preference", "decision", "task"}:
        raise ValueError("Unsupported memory category")
    if not sender_id or not content.strip():
        raise ValueError("Memory requires owner and content")
    from .vector_index import dumps
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        result = conn.execute(
            """INSERT INTO memory_records(short_code, sender_hash, category, content, source_type,
                   source_ref, version, vector_json, created_at, updated_at, confirmed_at)
               VALUES ('', ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)""",
            (_channel_sender_hash(sender_id), category, content.strip(), source_type, source_ref, dumps(content), now, now, now),
        )
        memory_id = int(result.lastrowid)
        code = f"M{_base36(memory_id).rjust(4, '0')}"
        conn.execute("UPDATE memory_records SET short_code = ? WHERE id = ?", (code, memory_id))
        return dict(conn.execute("SELECT * FROM memory_records WHERE id = ?", (memory_id,)).fetchone())


def memory_records_for_sender(sender_id: str) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM memory_records WHERE sender_hash = ? ORDER BY updated_at DESC",
            (_channel_sender_hash(sender_id),),
        ).fetchall()
        return [dict(row) for row in rows]


def memory_record_by_code(short_code: str, sender_id: str) -> dict | None:
    initialise()
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM memory_records WHERE short_code = ? AND sender_hash = ?",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        return dict(row) if row else None


def update_memory_record(short_code: str, sender_id: str, content: str, source_ref: str = "") -> dict | None:
    from .vector_index import dumps
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM memory_records WHERE short_code = ? AND sender_hash = ?",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        if not row:
            return None
        conn.execute(
            """INSERT INTO memory_record_history(memory_id, version, category, content, source_type,
                   source_ref, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (row["id"], row["version"], row["category"], row["content"], row["source_type"], row["source_ref"], now),
        )
        conn.execute(
            """UPDATE memory_records SET content = ?, source_ref = ?, version = version + 1,
                   vector_json = ?, updated_at = ?, confirmed_at = ? WHERE id = ?""",
            (content.strip(), source_ref, dumps(content), now, now, row["id"]),
        )
        return dict(conn.execute("SELECT * FROM memory_records WHERE id = ?", (row["id"],)).fetchone())


def delete_memory_record(short_code: str, sender_id: str) -> bool:
    initialise()
    with connection() as conn:
        row = conn.execute(
            "SELECT id FROM memory_records WHERE short_code = ? AND sender_hash = ?",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        if not row:
            return False
        conn.execute("DELETE FROM memory_record_history WHERE memory_id = ?", (row["id"],))
        conn.execute("DELETE FROM memory_records WHERE id = ?", (row["id"],))
        return True


def all_memory_records() -> list[dict]:
    initialise()
    with connection() as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM memory_records ORDER BY id")]


def all_knowledge_sources_with_chunks() -> list[dict]:
    initialise()
    with connection() as conn:
        sources = [dict(row) for row in conn.execute("SELECT * FROM knowledge_sources WHERE status = 'active' ORDER BY id")]
        for source in sources:
            source["chunks"] = [
                row["content"] for row in conn.execute(
                    "SELECT content FROM knowledge_chunks WHERE source_id = ? ORDER BY chunk_index", (source["id"],)
                )
            ]
        return sources


def import_memory_record(row: dict) -> dict:
    """Restore a confirmed portable record while preserving its one-way owner id."""
    from .vector_index import dumps
    required = {"short_code", "sender_hash", "category", "content"}
    if not required.issubset(row):
        raise ValueError("Invalid portable memory record")
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        conn.execute(
            """INSERT INTO memory_records(short_code, sender_hash, category, content, source_type,
                   source_ref, version, vector_json, created_at, updated_at, confirmed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(short_code) DO UPDATE SET sender_hash=excluded.sender_hash, category=excluded.category,
                   content=excluded.content, source_type=excluded.source_type, source_ref=excluded.source_ref,
                   version=excluded.version, vector_json=excluded.vector_json, updated_at=excluded.updated_at,
                   confirmed_at=excluded.confirmed_at""",
            (row["short_code"], row["sender_hash"], row["category"], row["content"], row.get("source_type", "import"),
             row.get("source_ref", "portable"), int(row.get("version", 1)), dumps(row["content"]),
             row.get("created_at", now), row.get("updated_at", now), row.get("confirmed_at", now)),
        )
        return dict(conn.execute("SELECT * FROM memory_records WHERE short_code = ?", (row["short_code"],)).fetchone())


def create_life_monitor_draft(sender_id: str, task_id: int, kind: str, title: str, config_json: str, interval_minutes: int) -> dict:
    if interval_minutes < 30:
        raise ValueError("监控频率不能低于 30 分钟")
    initialise()
    now = datetime.now(timezone.utc)
    with connection() as conn:
        result = conn.execute(
            """INSERT INTO life_monitors(short_code, sender_hash, task_id, kind, title, config_json,
                   interval_minutes, status, next_check_at, created_at, updated_at)
               VALUES ('', ?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?)""",
            (_channel_sender_hash(sender_id), task_id, kind, title, config_json, interval_minutes,
             now.isoformat(), now.isoformat(), now.isoformat()),
        )
        monitor_id = int(result.lastrowid)
        code = f"L{_base36(monitor_id).rjust(4, '0')}"
        conn.execute("UPDATE life_monitors SET short_code = ? WHERE id = ?", (code, monitor_id))
        return dict(conn.execute("SELECT * FROM life_monitors WHERE id = ?", (monitor_id,)).fetchone())


def life_monitor_by_code(short_code: str, sender_id: str) -> dict | None:
    initialise()
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM life_monitors WHERE short_code = ? AND sender_hash = ?",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        return dict(row) if row else None


def activate_life_monitor(task_id: int, sender_id: str) -> dict | None:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        conn.execute(
            "UPDATE life_monitors SET status='active', next_check_at=?, updated_at=? WHERE task_id=? AND sender_hash=? AND status='draft'",
            (now, now, task_id, _channel_sender_hash(sender_id)),
        )
        row = conn.execute("SELECT * FROM life_monitors WHERE task_id=?", (task_id,)).fetchone()
        return dict(row) if row else None


def life_monitors_for_sender(sender_id: str, limit: int = 30) -> list[dict]:
    initialise()
    with connection() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT * FROM life_monitors WHERE sender_hash=? ORDER BY id DESC LIMIT ?",
            (_channel_sender_hash(sender_id), limit),
        )]


def recent_life_monitors_all(limit: int = 30) -> list[dict]:
    initialise()
    with connection() as conn:
        return [dict(row) for row in conn.execute(
            """SELECT short_code, task_id, kind, title, interval_minutes, status, last_summary,
                      consecutive_failures, last_checked_at, next_check_at, created_at
               FROM life_monitors ORDER BY id DESC LIMIT ?""", (limit,)
        )]


def cancel_life_monitor(short_code: str, sender_id: str) -> bool:
    initialise()
    with connection() as conn:
        result = conn.execute(
            "UPDATE life_monitors SET status='cancelled', updated_at=? WHERE short_code=? AND sender_hash=? AND status IN ('draft','active','failed')",
            (datetime.now(timezone.utc).isoformat(), short_code.upper(), _channel_sender_hash(sender_id)),
        )
        return result.rowcount == 1


def claim_due_life_monitors(now_value: str, limit: int = 10) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM life_monitors WHERE status='active' AND next_check_at<=? ORDER BY next_check_at LIMIT ?",
            (now_value, limit),
        ).fetchall()
        claimed = []
        for row in rows:
            result = conn.execute(
                "UPDATE life_monitors SET status='checking', updated_at=? WHERE id=? AND status='active'",
                (now_value, row["id"]),
            )
            if result.rowcount:
                claimed.append(dict(row))
        return claimed


def finish_life_monitor_check(monitor_id: int, fingerprint: str, summary: str, changed: bool, now: datetime) -> dict:
    initialise()
    with connection() as conn:
        row = conn.execute("SELECT * FROM life_monitors WHERE id=?", (monitor_id,)).fetchone()
        if not row:
            raise ValueError("Monitor not found")
        next_check = now + timedelta(minutes=int(row["interval_minutes"]))
        conn.execute(
            """UPDATE life_monitors SET status='active', last_fingerprint=?, last_summary=?, consecutive_failures=0,
                   last_checked_at=?, next_check_at=?, updated_at=? WHERE id=?""",
            (fingerprint, summary, now.isoformat(), next_check.isoformat(), now.isoformat(), monitor_id),
        )
        conn.execute(
            "INSERT INTO life_monitor_runs(monitor_id,status,summary,changed,created_at) VALUES (?,'completed',?,?,?)",
            (monitor_id, summary, int(changed), now.isoformat()),
        )
        return dict(conn.execute("SELECT * FROM life_monitors WHERE id=?", (monitor_id,)).fetchone())


def fail_life_monitor_check(monitor_id: int, error: str, now: datetime) -> dict:
    initialise()
    with connection() as conn:
        row = conn.execute("SELECT * FROM life_monitors WHERE id=?", (monitor_id,)).fetchone()
        if not row:
            raise ValueError("Monitor not found")
        failures = int(row["consecutive_failures"]) + 1
        delay = min(360, 15 * (2 ** min(failures - 1, 4)))
        status = "failed" if failures >= 5 else "active"
        conn.execute(
            """UPDATE life_monitors SET status=?, consecutive_failures=?, next_check_at=?, updated_at=? WHERE id=?""",
            (status, failures, (now + timedelta(minutes=delay)).isoformat(), now.isoformat(), monitor_id),
        )
        conn.execute(
            "INSERT INTO life_monitor_runs(monitor_id,status,error,created_at) VALUES (?,'failed',?,?)",
            (monitor_id, error[:500], now.isoformat()),
        )
        return dict(conn.execute("SELECT * FROM life_monitors WHERE id=?", (monitor_id,)).fetchone())


def create_contact(sender_id: str, item: dict, source_type: str, source_ref: str = "") -> dict:
    initialise()
    name = str(item.get("name") or "").strip()
    if not name:
        raise ValueError("联系人姓名不能为空")
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        result = conn.execute(
            """INSERT INTO contacts(short_code,sender_hash,name,relationship,email,notes,last_contact_at,
                   follow_up_at,source_type,source_ref,version,created_at,updated_at)
               VALUES ('',?,?,?,?,?,?,?,?,?,1,?,?)""",
            (_channel_sender_hash(sender_id), name, str(item.get("relationship") or "").strip(),
             str(item.get("email") or "").strip(), str(item.get("notes") or "").strip(),
             item.get("last_contact_at"), item.get("follow_up_at"), source_type, source_ref, now, now),
        )
        contact_id = int(result.lastrowid)
        code = f"P{_base36(contact_id).rjust(4, '0')}"
        conn.execute("UPDATE contacts SET short_code=? WHERE id=?", (code, contact_id))
        return dict(conn.execute("SELECT * FROM contacts WHERE id=?", (contact_id,)).fetchone())


def contacts_for_sender(sender_id: str, limit: int = 50) -> list[dict]:
    initialise()
    with connection() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT * FROM contacts WHERE sender_hash=? ORDER BY updated_at DESC LIMIT ?",
            (_channel_sender_hash(sender_id), limit),
        )]


def recent_contacts_all(limit: int = 50) -> list[dict]:
    initialise()
    with connection() as conn:
        return [dict(row) for row in conn.execute(
            """SELECT short_code,name,relationship,last_contact_at,follow_up_at,source_type,version,created_at,updated_at
               FROM contacts ORDER BY id DESC LIMIT ?""", (limit,)
        )]


def contact_by_code(short_code: str, sender_id: str) -> dict | None:
    initialise()
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM contacts WHERE short_code=? AND sender_hash=?",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        return dict(row) if row else None


def update_contact(short_code: str, sender_id: str, changes: dict) -> dict | None:
    import json
    initialise()
    allowed = {"name", "relationship", "email", "notes", "last_contact_at", "follow_up_at"}
    values = {key: value for key, value in changes.items() if key in allowed}
    if not values:
        raise ValueError("没有可修改字段")
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM contacts WHERE short_code=? AND sender_hash=?",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        if not row:
            return None
        snapshot = {key: row[key] for key in allowed}
        conn.execute(
            "INSERT INTO contact_history(contact_id,version,snapshot_json,changed_at) VALUES (?,?,?,?)",
            (row["id"], row["version"], json.dumps(snapshot, ensure_ascii=False), now),
        )
        assignments = ",".join(f"{key}=?" for key in values)
        conn.execute(
            f"UPDATE contacts SET {assignments},version=version+1,updated_at=? WHERE id=?",
            (*values.values(), now, row["id"]),
        )
        return dict(conn.execute("SELECT * FROM contacts WHERE id=?", (row["id"],)).fetchone())


def delete_contact(short_code: str, sender_id: str) -> bool:
    initialise()
    with connection() as conn:
        row = conn.execute(
            "SELECT id FROM contacts WHERE short_code=? AND sender_hash=?",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        if not row:
            return False
        conn.execute("DELETE FROM contact_history WHERE contact_id=?", (row["id"],))
        conn.execute("DELETE FROM contacts WHERE id=?", (row["id"],))
        return True


def knowledge_source_by_code(short_code: str, sender_id: str) -> dict | None:
    initialise()
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM knowledge_sources WHERE short_code = ? AND sender_hash = ? AND status = 'active'",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        return dict(row) if row else None


def delete_knowledge_source(short_code: str, sender_id: str) -> bool:
    initialise()
    with connection() as conn:
        row = conn.execute(
            "SELECT id FROM knowledge_sources WHERE short_code = ? AND sender_hash = ? AND status = 'active'",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        if not row:
            return False
        source_id = int(row["id"])
        conn.execute("DELETE FROM knowledge_chunks WHERE source_id = ?", (source_id,))
        conn.execute("DELETE FROM knowledge_sources WHERE id = ?", (source_id,))
        return True


def create_calendar_event_draft(
    sender_id: str, task_id: int, title: str, starts_at: str, ends_at: str, description: str = "",
    calendar_uid: str = "", replaces_event_id: int | None = None, sequence: int = 0,
) -> dict:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        result = conn.execute(
            """INSERT INTO calendar_events(
                   short_code, sender_hash, task_id, title, starts_at, ends_at, description,
                   calendar_uid, replaces_event_id, sequence, status, created_at, updated_at
               ) VALUES ('', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)""",
            (_channel_sender_hash(sender_id), task_id, title, starts_at, ends_at, description,
             calendar_uid, replaces_event_id, sequence, now, now),
        )
        event_id = int(result.lastrowid)
        code = f"C{_base36(event_id).rjust(4, '0')}"
        conn.execute("UPDATE calendar_events SET short_code = ? WHERE id = ?", (code, event_id))
        return dict(conn.execute("SELECT * FROM calendar_events WHERE id = ?", (event_id,)).fetchone())


def calendar_event_by_code(short_code: str, sender_id: str | None = None) -> dict | None:
    initialise()
    with connection() as conn:
        if sender_id:
            row = conn.execute(
                "SELECT * FROM calendar_events WHERE short_code = ? AND sender_hash = ?",
                (short_code.upper(), _channel_sender_hash(sender_id)),
            ).fetchone()
        else:
            row = conn.execute("SELECT * FROM calendar_events WHERE short_code = ?", (short_code.upper(),)).fetchone()
        return dict(row) if row else None


def calendar_event_by_task(task_id: int) -> dict | None:
    initialise()
    with connection() as conn:
        row = conn.execute("SELECT * FROM calendar_events WHERE task_id = ?", (task_id,)).fetchone()
        return dict(row) if row else None


def calendar_event_by_id(event_id: int) -> dict | None:
    initialise()
    with connection() as conn:
        row = conn.execute("SELECT * FROM calendar_events WHERE id = ?", (event_id,)).fetchone()
        return dict(row) if row else None


def calendar_task_belongs_to_sender(task_id: int, sender_id: str) -> bool:
    event = calendar_event_by_task(task_id)
    return bool(event and event["sender_hash"] == _channel_sender_hash(sender_id))


def activate_calendar_download(
    task_id: int, token_hash: str, expires_at: str, ics_content: bytes, calendar_uid: str = "", sequence: int = 0
) -> dict:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        result = conn.execute(
            """UPDATE calendar_events SET status = 'created', download_token_hash = ?, download_expires_at = ?,
                      ics_content = ?, calendar_uid = ?, sequence = ?, updated_at = ?
               WHERE task_id = ? AND status = 'draft'""",
            (token_hash, expires_at, ics_content, calendar_uid, sequence, now, task_id),
        )
        if result.rowcount != 1:
            raise ValueError("Calendar draft is missing or already created")
        event = conn.execute("SELECT * FROM calendar_events WHERE task_id = ?", (task_id,)).fetchone()
        if event["replaces_event_id"]:
            conn.execute(
                "UPDATE calendar_events SET status = 'superseded', updated_at = ? WHERE id = ? AND status != 'cancelled'",
                (now, event["replaces_event_id"]),
            )
        return dict(event)


def claim_calendar_download(token_hash: str) -> dict | None:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        row = conn.execute(
            """SELECT * FROM calendar_events WHERE download_token_hash = ? AND status = 'created'
               AND download_expires_at > ? AND downloaded_at IS NULL""",
            (token_hash, now),
        ).fetchone()
        if row is None:
            return None
        result = conn.execute(
            """UPDATE calendar_events SET status = 'downloaded', download_token_hash = NULL,
                      ics_content = NULL, downloaded_at = ?, updated_at = ?
               WHERE id = ? AND status = 'created'""",
            (now, now, row["id"]),
        )
        return dict(row) if result.rowcount == 1 else None


def calendar_download_available(token_hash: str) -> bool:
    """Check a link without consuming it, so chat preview crawlers cannot spend the download."""
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        row = conn.execute(
            """SELECT 1 FROM calendar_events WHERE download_token_hash = ? AND status = 'created'
               AND download_expires_at > ? AND downloaded_at IS NULL""",
            (token_hash, now),
        ).fetchone()
        return row is not None


def recent_calendar_events(sender_id: str, limit: int = 10) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM calendar_events WHERE sender_hash = ? ORDER BY id DESC LIMIT ?",
            (_channel_sender_hash(sender_id), limit),
        ).fetchall()
        return [dict(row) for row in rows]


def calendar_events_in_range(sender_id: str, starts_before: str, ends_after: str) -> list[dict]:
    """Return non-cancelled local calendar records overlapping a UTC interval."""
    initialise()
    with connection() as conn:
        rows = conn.execute(
            """SELECT * FROM calendar_events
               WHERE sender_hash = ? AND status NOT IN ('cancelled', 'superseded') AND starts_at < ? AND ends_at > ?
               ORDER BY starts_at, ends_at""",
            (_channel_sender_hash(sender_id), starts_before, ends_after),
        ).fetchall()
        return [dict(row) for row in rows]


def cancel_calendar_event(short_code: str, sender_id: str) -> dict | None:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM calendar_events WHERE short_code = ? AND sender_hash = ?",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        if row is None or row["status"] not in {"draft", "created"}:
            return dict(row) if row else None
        conn.execute(
            """UPDATE calendar_events SET status = 'cancelled', download_token_hash = NULL,
                      download_expires_at = NULL, ics_content = NULL, updated_at = ? WHERE id = ?""",
            (now, row["id"]),
        )
        updated = conn.execute("SELECT * FROM calendar_events WHERE id = ?", (row["id"],)).fetchone()
        return dict(updated)


def cancel_calendar_event_confirmed(short_code: str) -> dict | None:
    """Cancel a local record after its separate owner-bound confirmation was accepted."""
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        row = conn.execute("SELECT * FROM calendar_events WHERE short_code = ?", (short_code.upper(),)).fetchone()
        if row is None or row["status"] in {"cancelled", "superseded"}:
            return dict(row) if row else None
        conn.execute(
            """UPDATE calendar_events SET status = 'cancelled', download_token_hash = NULL,
                      download_expires_at = NULL, ics_content = NULL, updated_at = ? WHERE id = ?""",
            (now, row["id"]),
        )
        conn.execute(
            "UPDATE confirmation_requests SET status = 'cancelled' WHERE task_id = ? AND status = 'pending'",
            (row["task_id"],),
        )
        conn.execute(
            "UPDATE tasks SET status = 'cancelled', updated_at = ? WHERE id = ? AND status = 'awaiting_confirmation'",
            (now, row["task_id"]),
        )
        updated = dict(conn.execute("SELECT * FROM calendar_events WHERE id = ?", (row["id"],)).fetchone())
        updated["previous_status"] = row["status"]
        return updated


def recent_calendar_events_all(limit: int = 20) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            """SELECT short_code, task_id, title, starts_at, ends_at, status, created_at, updated_at, downloaded_at
               FROM calendar_events ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]


def create_email_draft(sender_id: str, task_id: int, recipient: str, subject: str, body: str) -> dict:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        result = conn.execute(
            """INSERT INTO email_drafts(
                   short_code, sender_hash, task_id, recipient, subject, body, status, created_at, updated_at
               ) VALUES ('', ?, ?, ?, ?, ?, 'draft', ?, ?)""",
            (_channel_sender_hash(sender_id), task_id, recipient, subject, body, now, now),
        )
        draft_id = int(result.lastrowid)
        short_code = f"E{_base36(draft_id).rjust(4, '0')}"
        conn.execute("UPDATE email_drafts SET short_code = ? WHERE id = ?", (short_code, draft_id))
        return dict(conn.execute("SELECT * FROM email_drafts WHERE id = ?", (draft_id,)).fetchone())


def email_draft_by_code(short_code: str, sender_id: str | None = None) -> dict | None:
    initialise()
    with connection() as conn:
        if sender_id:
            row = conn.execute(
                "SELECT * FROM email_drafts WHERE short_code = ? AND sender_hash = ?",
                (short_code.upper(), _channel_sender_hash(sender_id)),
            ).fetchone()
        else:
            row = conn.execute("SELECT * FROM email_drafts WHERE short_code = ?", (short_code.upper(),)).fetchone()
        return dict(row) if row else None


def email_draft_by_task(task_id: int) -> dict | None:
    initialise()
    with connection() as conn:
        row = conn.execute("SELECT * FROM email_drafts WHERE task_id = ?", (task_id,)).fetchone()
        return dict(row) if row else None


def email_task_belongs_to_sender(task_id: int, sender_id: str) -> bool:
    draft = email_draft_by_task(task_id)
    return bool(draft and draft["sender_hash"] == _channel_sender_hash(sender_id))


def claim_email_draft_for_send(task_id: int) -> dict | None:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        result = conn.execute(
            """UPDATE email_drafts SET status = 'sending', attempts = attempts + 1, last_error = '', updated_at = ?
               WHERE task_id = ? AND status = 'draft'""",
            (now, task_id),
        )
        if result.rowcount != 1:
            return None
        return dict(conn.execute("SELECT * FROM email_drafts WHERE task_id = ?", (task_id,)).fetchone())


def complete_email_send(task_id: int, provider_message_id: str) -> dict:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        conn.execute(
            """UPDATE email_drafts SET status = 'sent', provider_message_id = ?, last_error = '',
                      updated_at = ?, sent_at = ? WHERE task_id = ? AND status = 'sending'""",
            (provider_message_id[:255], now, now, task_id),
        )
        return dict(conn.execute("SELECT * FROM email_drafts WHERE task_id = ?", (task_id,)).fetchone())


def fail_email_send(task_id: int, error_text: str) -> dict:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        conn.execute(
            """UPDATE email_drafts SET status = 'failed', last_error = ?, updated_at = ?
               WHERE task_id = ? AND status = 'sending'""",
            (error_text[:500], now, task_id),
        )
        return dict(conn.execute("SELECT * FROM email_drafts WHERE task_id = ?", (task_id,)).fetchone())


def cancel_email_draft(short_code: str, sender_id: str) -> dict | None:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        result = conn.execute(
            """UPDATE email_drafts SET status = 'cancelled', updated_at = ?
               WHERE short_code = ? AND sender_hash = ? AND status = 'draft'""",
            (now, short_code.upper(), _channel_sender_hash(sender_id)),
        )
        if result.rowcount != 1:
            return None
        return dict(conn.execute("SELECT * FROM email_drafts WHERE short_code = ?", (short_code.upper(),)).fetchone())


def recent_email_drafts(sender_id: str, limit: int = 10) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM email_drafts WHERE sender_hash = ? ORDER BY id DESC LIMIT ?",
            (_channel_sender_hash(sender_id), limit),
        ).fetchall()
        return [dict(row) for row in rows]


def recent_email_drafts_all(limit: int = 20) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            """SELECT short_code, task_id, recipient, subject, status, attempts, last_error, created_at, updated_at, sent_at
               FROM email_drafts ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]


def upsert_inbox_item(sender_id: str, source_task_id: int, uid_hash: str, item: dict) -> dict:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    sender_hash = _channel_sender_hash(sender_id)
    with connection() as conn:
        existing = conn.execute(
            "SELECT * FROM inbox_items WHERE sender_hash = ? AND uid_hash = ?", (sender_hash, uid_hash)
        ).fetchone()
        if existing:
            conn.execute(
                """UPDATE inbox_items SET source_task_id = ?, sender_name = ?, sender_address = ?, subject = ?,
                          sent_at = ?, snippet = ?, attachments = ?, signals = ?, updated_at = ? WHERE id = ?""",
                (source_task_id, item.get("sender_name", ""), item.get("sender_address", ""), item["subject"],
                 item.get("sent_at", ""), item.get("snippet", ""), item.get("attachments", "[]"),
                 item.get("signals", "[]"), now, existing["id"]),
            )
            return dict(conn.execute("SELECT * FROM inbox_items WHERE id = ?", (existing["id"],)).fetchone())
        result = conn.execute(
            """INSERT INTO inbox_items(
                   short_code, sender_hash, source_task_id, uid_hash, sender_name, sender_address,
                   subject, sent_at, snippet, attachments, signals, created_at, updated_at
               ) VALUES ('', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (sender_hash, source_task_id, uid_hash, item.get("sender_name", ""), item.get("sender_address", ""),
             item["subject"], item.get("sent_at", ""), item.get("snippet", ""), item.get("attachments", "[]"),
             item.get("signals", "[]"), now, now),
        )
        item_id = int(result.lastrowid)
        code = f"I{_base36(item_id).rjust(4, '0')}"
        conn.execute("UPDATE inbox_items SET short_code = ? WHERE id = ?", (code, item_id))
        return dict(conn.execute("SELECT * FROM inbox_items WHERE id = ?", (item_id,)).fetchone())


def inbox_item_by_code(short_code: str, sender_id: str) -> dict | None:
    initialise()
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM inbox_items WHERE short_code = ? AND sender_hash = ?",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        return dict(row) if row else None


def recent_inbox_items(sender_id: str, limit: int = 50) -> list[dict]:
    initialise()
    with connection() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT * FROM inbox_items WHERE sender_hash=? ORDER BY id DESC LIMIT ?",
            (_channel_sender_hash(sender_id), limit),
        )]


def create_coordination_step(
    parent_task_id: int, step_index: int, worker_name: str, step_goal: str, depends_on: str = "[]"
) -> dict:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        conn.execute(
            """INSERT INTO coordination_steps(
                   parent_task_id, step_index, worker_name, step_goal, depends_on, status, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)""",
            (parent_task_id, step_index, worker_name, step_goal, depends_on, now, now),
        )
        row = conn.execute(
            "SELECT * FROM coordination_steps WHERE parent_task_id = ? AND step_index = ?",
            (parent_task_id, step_index),
        ).fetchone()
        return dict(row)


def update_coordination_step(
    parent_task_id: int,
    step_index: int,
    status: str,
    child_task_id: int | None = None,
    result_summary: str = "",
    error: str = "",
) -> dict:
    if status not in {"pending", "running", "completed", "failed", "blocked"}:
        raise ValueError("Unsupported coordination step status")
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        conn.execute(
            """UPDATE coordination_steps SET status = ?, child_task_id = COALESCE(?, child_task_id),
                      result_summary = ?, error = ?, updated_at = ?
               WHERE parent_task_id = ? AND step_index = ?""",
            (status, child_task_id, result_summary[:500], error[:500], now, parent_task_id, step_index),
        )
        row = conn.execute(
            "SELECT * FROM coordination_steps WHERE parent_task_id = ? AND step_index = ?",
            (parent_task_id, step_index),
        ).fetchone()
        if row is None:
            raise ValueError("Coordination step does not exist")
        return dict(row)


def coordination_steps(parent_task_id: int) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM coordination_steps WHERE parent_task_id = ? ORDER BY step_index",
            (parent_task_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def latest_completed_task(task_type: str) -> dict | None:
    initialise()
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM tasks WHERE task_type = ? AND status = 'completed' ORDER BY id DESC LIMIT 1",
            (task_type,),
        ).fetchone()
        return dict(row) if row else None


def create_personal_task_drafts(
    sender_id: str, capture_task_id: int, source_type: str, source_task_id: int | None, items: list[dict]
) -> list[dict]:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    created: list[dict] = []
    with connection() as conn:
        for item in items:
            result = conn.execute(
                """INSERT INTO personal_tasks(
                       short_code, sender_hash, capture_task_id, source_type, source_task_id, title, owner,
                       due_at, due_text, priority, dependencies, status, created_at, updated_at
                   ) VALUES ('', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)""",
                (
                    _channel_sender_hash(sender_id), capture_task_id, source_type, source_task_id,
                    item["title"], item.get("owner", ""), item.get("due_at"), item.get("due_text", ""),
                    item.get("priority", "normal"), item.get("dependencies", "[]"), now, now,
                ),
            )
            item_id = int(result.lastrowid)
            code = f"T{_base36(item_id).rjust(4, '0')}"
            conn.execute("UPDATE personal_tasks SET short_code = ? WHERE id = ?", (code, item_id))
            created.append(dict(conn.execute("SELECT * FROM personal_tasks WHERE id = ?", (item_id,)).fetchone()))
    return created


def personal_tasks_by_capture(capture_task_id: int) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM personal_tasks WHERE capture_task_id = ? ORDER BY id", (capture_task_id,)
        ).fetchall()
        return [dict(row) for row in rows]


def personal_task_capture_belongs_to_sender(capture_task_id: int, sender_id: str) -> bool:
    rows = personal_tasks_by_capture(capture_task_id)
    expected = _channel_sender_hash(sender_id)
    return bool(rows and all(row["sender_hash"] == expected for row in rows))


def activate_personal_task_drafts(capture_task_id: int) -> list[dict]:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        result = conn.execute(
            "UPDATE personal_tasks SET status = 'active', updated_at = ? WHERE capture_task_id = ? AND status = 'draft'",
            (now, capture_task_id),
        )
        if result.rowcount < 1:
            raise ValueError("Personal task drafts are missing or already activated")
        rows = conn.execute(
            "SELECT * FROM personal_tasks WHERE capture_task_id = ? ORDER BY id", (capture_task_id,)
        ).fetchall()
        return [dict(row) for row in rows]


def personal_task_by_code(short_code: str, sender_id: str) -> dict | None:
    initialise()
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM personal_tasks WHERE short_code = ? AND sender_hash = ?",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        return dict(row) if row else None


def recent_personal_tasks(sender_id: str, limit: int = 30) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            """SELECT * FROM personal_tasks WHERE sender_hash = ? AND status != 'draft'
               ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'completed' THEN 1 ELSE 2 END,
                        CASE WHEN due_at IS NULL THEN 1 ELSE 0 END, due_at, id DESC LIMIT ?""",
            (_channel_sender_hash(sender_id), limit),
        ).fetchall()
        return [dict(row) for row in rows]


def set_personal_task_status(short_code: str, sender_id: str, status: str) -> dict | None:
    if status not in {"active", "completed", "cancelled"}:
        raise ValueError("Unsupported personal task status")
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    completed_at = now if status == "completed" else None
    with connection() as conn:
        allowed = {"active": ("completed", "cancelled"), "completed": ("active",), "cancelled": ("active",)}
        current = conn.execute(
            "SELECT * FROM personal_tasks WHERE short_code = ? AND sender_hash = ?",
            (short_code.upper(), _channel_sender_hash(sender_id)),
        ).fetchone()
        if current is None or current["status"] not in allowed[status]:
            return None
        conn.execute(
            "UPDATE personal_tasks SET status = ?, completed_at = ?, updated_at = ? WHERE id = ?",
            (status, completed_at, now, current["id"]),
        )
        return dict(conn.execute("SELECT * FROM personal_tasks WHERE id = ?", (current["id"],)).fetchone())


def recent_personal_tasks_all(limit: int = 50) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            """SELECT short_code, capture_task_id, source_type, source_task_id, title, owner, due_at,
                      due_text, priority, dependencies, status, created_at, updated_at, completed_at
               FROM personal_tasks ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]


def claim_personal_task_brief(sender_id: str, brief_date: str, max_attempts: int = 3) -> dict | None:
    """Claim one nightly brief per owner and date, allowing bounded retries after failure."""
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    sender_hash = _channel_sender_hash(sender_id)
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM personal_task_briefs WHERE sender_hash = ? AND brief_date = ?",
            (sender_hash, brief_date),
        ).fetchone()
        if row is None:
            result = conn.execute(
                """INSERT INTO personal_task_briefs(
                       sender_hash, brief_date, status, attempts, created_at, updated_at
                   ) VALUES (?, ?, 'delivering', 1, ?, ?)""",
                (sender_hash, brief_date, now, now),
            )
            row = conn.execute("SELECT * FROM personal_task_briefs WHERE id = ?", (result.lastrowid,)).fetchone()
            return dict(row)
        if row["status"] != "failed" or int(row["attempts"]) >= max_attempts:
            return None
        if row["next_attempt_at"] and datetime.fromisoformat(row["next_attempt_at"]) > datetime.now(timezone.utc):
            return None
        conn.execute(
            """UPDATE personal_task_briefs
               SET status = 'delivering', attempts = attempts + 1, next_attempt_at = NULL, updated_at = ? WHERE id = ?""",
            (now, row["id"]),
        )
        return dict(conn.execute("SELECT * FROM personal_task_briefs WHERE id = ?", (row["id"],)).fetchone())


def complete_personal_task_brief(brief_id: int) -> None:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        conn.execute(
            """UPDATE personal_task_briefs SET status = 'delivered', last_error = '',
                      delivered_at = ?, updated_at = ? WHERE id = ? AND status = 'delivering'""",
            (now, now, brief_id),
        )


def fail_personal_task_brief(brief_id: int, error_text: str) -> None:
    initialise()
    now = datetime.now(timezone.utc)
    with connection() as conn:
        row = conn.execute("SELECT attempts FROM personal_task_briefs WHERE id = ?", (brief_id,)).fetchone()
        retry_at = now + timedelta(minutes=5 * int(row["attempts"] if row else 1))
        conn.execute(
            """UPDATE personal_task_briefs SET status = 'failed', last_error = ?, next_attempt_at = ?, updated_at = ?
               WHERE id = ? AND status = 'delivering'""",
            (error_text[:500], retry_at.isoformat(), now.isoformat(), brief_id),
        )


def personal_task_brief_delivery_due(brief_date: str, now_value: str, max_attempts: int = 3) -> bool:
    """Avoid remote owner lookups when today's single-owner brief is already settled."""
    initialise()
    with connection() as conn:
        rows = conn.execute(
            "SELECT status, attempts, next_attempt_at FROM personal_task_briefs WHERE brief_date = ?",
            (brief_date,),
        ).fetchall()
    if not rows:
        return True
    current = datetime.fromisoformat(now_value)
    return any(
        row["status"] == "failed"
        and int(row["attempts"]) < max_attempts
        and (not row["next_attempt_at"] or datetime.fromisoformat(row["next_attempt_at"]) <= current)
        for row in rows
    )


def personal_task_brief_status(sender_id: str, brief_date: str) -> dict | None:
    initialise()
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM personal_task_briefs WHERE sender_hash = ? AND brief_date = ?",
            (_channel_sender_hash(sender_id), brief_date),
        ).fetchone()
        return dict(row) if row else None


def create_task(task_type: str, user_request: str, permission_level: str, status: str = "running") -> int:
    if permission_level not in {"read", "prepare", "external", "irreversible"}:
        raise ValueError("Unsupported permission level")
    if status not in {"running", "awaiting_confirmation"}:
        raise ValueError("Unsupported initial task status")
    now = datetime.now(timezone.utc).isoformat()
    initialise()
    with connection() as conn:
        result = conn.execute(
            """
            INSERT INTO tasks(task_type, user_request, status, permission_level, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (task_type, user_request, status, permission_level, now, now),
        )
        return int(result.lastrowid)


def complete_task(task_id: int, result_text: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    initialise()
    with connection() as conn:
        conn.execute(
            "UPDATE tasks SET status = ?, result = ?, updated_at = ?, completed_at = ? WHERE id = ?",
            ("completed", result_text, now, now, task_id),
        )


def fail_task(task_id: int, error_text: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    initialise()
    with connection() as conn:
        conn.execute(
            "UPDATE tasks SET status = ?, error = ?, updated_at = ?, completed_at = ? WHERE id = ?",
            ("failed", error_text, now, now, task_id),
        )


def cancel_task(task_id: int, result_text: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    initialise()
    with connection() as conn:
        conn.execute(
            "UPDATE tasks SET status = ?, result = ?, updated_at = ?, completed_at = ? WHERE id = ?",
            ("cancelled", result_text, now, now, task_id),
        )


def mark_task_authorized_pending_adapter(task_id: int, result_text: str) -> None:
    """Record authorization without claiming an unavailable external action ran."""
    now = datetime.now(timezone.utc).isoformat()
    initialise()
    with connection() as conn:
        conn.execute(
            "UPDATE tasks SET status = ?, result = ?, updated_at = ? WHERE id = ?",
            ("authorized_pending_adapter", result_text, now, task_id),
        )


def create_confirmation_request(
    task_id: int, action_kind: str, plan_json: str, confirmation_code: str, expires_at: str | None = None
) -> int:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    expiry = expires_at or (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
    with connection() as conn:
        result = conn.execute(
            """
            INSERT INTO confirmation_requests(task_id, action_kind, plan_json, confirmation_code, status, created_at, expires_at)
            VALUES (?, ?, ?, ?, 'pending', ?, ?)
            """,
            (task_id, action_kind, plan_json, confirmation_code, now, expiry),
        )
        return int(result.lastrowid)


def pending_confirmation_requests(task_id: int | None = None) -> list[dict]:
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        conn.execute(
            "UPDATE confirmation_requests SET status = 'expired' WHERE status = 'pending' AND expires_at IS NOT NULL AND expires_at <= ?",
            (now,),
        )
        if task_id is None:
            rows = conn.execute("SELECT * FROM confirmation_requests WHERE status = 'pending' ORDER BY id DESC").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM confirmation_requests WHERE status = 'pending' AND task_id = ? ORDER BY id DESC", (task_id,)
            ).fetchall()
        return [dict(row) for row in rows]


def confirm_confirmation_request(request_id: int, confirmation_code: str) -> dict:
    """Atomically confirm a pending request only when the displayed code matches."""
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        row = conn.execute("SELECT * FROM confirmation_requests WHERE id = ?", (request_id,)).fetchone()
        if row is None:
            raise ValueError("Confirmation request does not exist")
        request = dict(row)
        if request["status"] != "pending":
            raise ValueError("Confirmation request is no longer pending")
        if request["expires_at"] and request["expires_at"] <= now:
            conn.execute("UPDATE confirmation_requests SET status = 'expired' WHERE id = ? AND status = 'pending'", (request_id,))
            raise ValueError("Confirmation request has expired; create a new draft")
        if confirmation_code.strip() != request["confirmation_code"]:
            raise PermissionError("Confirmation code does not match")
        result = conn.execute(
            "UPDATE confirmation_requests SET status = 'confirmed', confirmed_at = ? WHERE id = ? AND status = 'pending'",
            (now, request_id),
        )
        if result.rowcount != 1:
            raise ValueError("Confirmation request changed; refresh and try again")
        request["status"] = "confirmed"
        request["confirmed_at"] = now
        return request


def cancel_confirmation_request(request_id: int) -> dict:
    """Cancel a pending confirmation request so its code can never authorize execution."""
    initialise()
    with connection() as conn:
        row = conn.execute("SELECT * FROM confirmation_requests WHERE id = ?", (request_id,)).fetchone()
        if row is None:
            raise ValueError("Confirmation request does not exist")
        request = dict(row)
        if request["status"] != "pending":
            raise ValueError("Only a pending confirmation request can be cancelled")
        result = conn.execute(
            "UPDATE confirmation_requests SET status = 'cancelled' WHERE id = ? AND status = 'pending'", (request_id,)
        )
        if result.rowcount != 1:
            raise ValueError("Confirmation request changed; refresh and try again")
        request["status"] = "cancelled"
        return request


def confirmed_confirmation_requests(task_id: int, action_kind: str) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT * FROM confirmation_requests
            WHERE task_id = ? AND action_kind = ? AND status = 'confirmed'
            ORDER BY id DESC
            """,
            (task_id, action_kind),
        ).fetchall()
        return [dict(row) for row in rows]


def record_adapter_execution(task_id: int, adapter_id: str, action_kind: str, status: str, evidence_json: str) -> int:
    initialise()
    with connection() as conn:
        result = conn.execute(
            """
            INSERT INTO adapter_executions(task_id, adapter_id, action_kind, status, evidence_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (task_id, adapter_id, action_kind, status, evidence_json, datetime.now(timezone.utc).isoformat()),
        )
        return int(result.lastrowid)


def adapter_executions(task_id: int) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute("SELECT * FROM adapter_executions WHERE task_id = ? ORDER BY id", (task_id,)).fetchall()
        return [dict(row) for row in rows]


def acceptance_checks() -> dict[str, dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute("SELECT * FROM acceptance_checks").fetchall()
        return {row["check_key"]: dict(row) for row in rows}


def set_acceptance_check(check_key: str, status: str, note: str = "") -> None:
    if status not in {"accepted", "pending"}:
        raise ValueError("Unsupported acceptance status")
    initialise()
    now = datetime.now(timezone.utc).isoformat()
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO acceptance_checks(check_key, status, note, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(check_key) DO UPDATE SET status = excluded.status, note = excluded.note, updated_at = excluded.updated_at
            """,
            (check_key, status, note.strip(), now),
        )


def record_task_event(task_id: int, event_type: str, details: str) -> None:
    initialise()
    with connection() as conn:
        conn.execute(
            "INSERT INTO task_events(task_id, event_type, details, created_at) VALUES (?, ?, ?, ?)",
            (task_id, event_type, details, datetime.now(timezone.utc).isoformat()),
        )


def recent_tasks(limit: int = 20) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute("SELECT * FROM tasks ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]


def task_by_id(task_id: int) -> dict | None:
    initialise()
    with connection() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return dict(row) if row else None


def task_events(task_id: int) -> list[dict]:
    initialise()
    with connection() as conn:
        rows = conn.execute("SELECT * FROM task_events WHERE task_id = ? ORDER BY id", (task_id,))
        return [dict(row) for row in rows]


def delete_task(task_id: int) -> None:
    initialise()
    with connection() as conn:
        conn.execute("DELETE FROM task_events WHERE task_id = ?", (task_id,))
        conn.execute("DELETE FROM confirmation_requests WHERE task_id = ?", (task_id,))
        conn.execute("DELETE FROM adapter_executions WHERE task_id = ?", (task_id,))
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))


def get_user_memory(category: str) -> str:
    initialise()
    with connection() as conn:
        row = conn.execute("SELECT content FROM user_memories WHERE category = ?", (category,)).fetchone()
        return row["content"] if row else ""


def set_user_memory(category: str, content: str) -> None:
    if not content.strip():
        raise ValueError("Memory content cannot be empty")
    now = datetime.now(timezone.utc).isoformat()
    initialise()
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO user_memories(category, content, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(category) DO UPDATE SET content = excluded.content, updated_at = excluded.updated_at
            """,
            (category, content.strip(), now, now),
        )


def delete_user_memory(category: str) -> None:
    initialise()
    with connection() as conn:
        conn.execute("DELETE FROM user_memories WHERE category = ?", (category,))
