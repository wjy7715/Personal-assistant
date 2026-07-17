"""Structured contract implemented by every external-tool adapter."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class AdapterExecutionRequest:
    task_id: int
    action_kind: str
    requested_goal: str
    confirmed_request_id: int
    plan: dict


@dataclass(frozen=True)
class AdapterExecutionResult:
    adapter_id: str
    status: str
    summary: str
    evidence: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status not in {"executed", "not_configured", "failed"}:
            raise ValueError("Unsupported adapter execution status")
