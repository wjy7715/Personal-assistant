"""Central authorization policy for every present and future Agent action."""

from __future__ import annotations

from dataclasses import dataclass

PERMISSION_LEVELS = {"read", "prepare", "external", "irreversible"}


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    status: str
    reason: str


def authorize(permission_level: str, explicitly_requested: bool) -> PolicyDecision:
    if permission_level not in PERMISSION_LEVELS:
        raise ValueError("Unsupported permission level")
    if permission_level == "read":
        return PolicyDecision(True, "running", "只读操作可自动执行。")
    if permission_level == "prepare" and explicitly_requested:
        return PolicyDecision(True, "running", "用户已明确要求本地准备操作。")
    if permission_level == "prepare":
        return PolicyDecision(False, "awaiting_confirmation", "本地准备操作需要用户明确请求。")
    if permission_level == "external":
        return PolicyDecision(False, "awaiting_confirmation", "对外操作必须经用户确认。")
    return PolicyDecision(False, "awaiting_confirmation", "不可逆操作必须经用户二次确认。")
