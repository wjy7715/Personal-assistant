"""Channel boundary for future messaging integrations.

Only the local simulator is enabled. It lets us verify that a chat channel can
enter the same task lifecycle without controlling any third-party client.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from .database import record_channel_audit
from .orchestrator import run_personal_task

LOCAL_SIMULATOR = "local_simulator"
OWNER_SENDER_ID = "owner"
MAX_MESSAGE_LENGTH = 2_000


@dataclass(frozen=True)
class ChannelReply:
    task_id: int | None
    text: str
    mode: str


def _sender_fingerprint(sender_id: str) -> str:
    return hashlib.sha256(sender_id.encode("utf-8")).hexdigest()[:12]


def handle_incoming_message(channel: str, sender_id: str, text: str) -> ChannelReply:
    """Accept only the local owner simulator; external adapters stay disabled."""
    fingerprint = _sender_fingerprint(sender_id)
    if channel != LOCAL_SIMULATOR:
        record_channel_audit(channel, fingerprint, "incoming", "rejected_channel")
        raise PermissionError("This channel is not enabled")
    if sender_id != OWNER_SENDER_ID:
        record_channel_audit(channel, fingerprint, "incoming", "rejected_sender")
        raise PermissionError("Only the local owner simulator is allowed")
    message = text.strip()
    if not message:
        record_channel_audit(channel, fingerprint, "incoming", "rejected_empty")
        raise ValueError("Message cannot be empty")
    if len(message) > MAX_MESSAGE_LENGTH:
        record_channel_audit(channel, fingerprint, "incoming", "rejected_length")
        raise ValueError(f"Message exceeds {MAX_MESSAGE_LENGTH} characters")

    try:
        task = run_personal_task(message, entrypoint=channel)
        record_channel_audit(channel, fingerprint, "incoming", "accepted", task["task_id"])
        return ChannelReply(task_id=task["task_id"], text=task["response"], mode=task["trace"]["mode"])
    except Exception:
        record_channel_audit(channel, fingerprint, "incoming", "task_failed")
        raise
