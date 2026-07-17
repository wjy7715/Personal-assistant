"""Generate a local iCalendar draft; no calendar account is contacted."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

DEFAULT_TIMEZONE = "Asia/Shanghai"


@dataclass(frozen=True)
class CalendarIcsDraft:
    filename: str
    content: bytes
    evidence: dict[str, str]


def _escape_ics(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n").replace("\n", "\\n")


def calendar_event_uid(title: str, starts_at: datetime, ends_at: datetime) -> str:
    start_utc = starts_at.astimezone(timezone.utc)
    end_utc = ends_at.astimezone(timezone.utc)
    fingerprint = hashlib.sha256(f"{title}|{start_utc.isoformat()}|{end_utc.isoformat()}".encode("utf-8")).hexdigest()[:24]
    return f"{fingerprint}@personal-assistant.local"


def create_calendar_ics_draft(
    title: str,
    starts_at: datetime,
    ends_at: datetime,
    description: str = "",
    uid: str = "",
    sequence: int = 0,
) -> CalendarIcsDraft:
    if not title.strip():
        raise ValueError("Calendar event title cannot be empty")
    if starts_at.tzinfo is None or ends_at.tzinfo is None:
        raise ValueError("Calendar times must include a timezone")
    if ends_at <= starts_at:
        raise ValueError("Calendar end time must be after start time")
    start_utc = starts_at.astimezone(timezone.utc)
    end_utc = ends_at.astimezone(timezone.utc)
    stamp = datetime.now(timezone.utc)
    event_uid = uid.strip() or calendar_event_uid(title, starts_at, ends_at)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Personal Assistant//Calendar Draft//EN",
        "CALSCALE:GREGORIAN",
        "BEGIN:VEVENT",
        f"UID:{_escape_ics(event_uid)}",
        f"SEQUENCE:{max(0, int(sequence))}",
        f"DTSTAMP:{stamp.strftime('%Y%m%dT%H%M%SZ')}",
        f"DTSTART:{start_utc.strftime('%Y%m%dT%H%M%SZ')}",
        f"DTEND:{end_utc.strftime('%Y%m%dT%H%M%SZ')}",
        f"SUMMARY:{_escape_ics(title.strip())}",
        f"DESCRIPTION:{_escape_ics(description.strip())}",
        "END:VEVENT",
        "END:VCALENDAR",
        "",
    ]
    filename = f"calendar-draft-{start_utc.strftime('%Y%m%d-%H%M')}.ics"
    return CalendarIcsDraft(
        filename=filename,
        content="\r\n".join(lines).encode("utf-8"),
        evidence={
            "format": "ics",
            "timezone": DEFAULT_TIMEZONE,
            "start_utc": start_utc.isoformat(),
            "end_utc": end_utc.isoformat(),
            "external_calendar_contacted": "false",
        },
    )
