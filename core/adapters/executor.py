"""Execute only an already-confirmed action through a registered adapter."""

from __future__ import annotations

import json

from ..database import confirmed_confirmation_requests, task_by_id
from .contracts import AdapterExecutionRequest, AdapterExecutionResult
from .registry import DEFAULT_ADAPTER_REGISTRY, AdapterRegistry


def execute_confirmed_action(task_id: int, action_kind: str, registry: AdapterRegistry = DEFAULT_ADAPTER_REGISTRY) -> AdapterExecutionResult:
    task = task_by_id(task_id)
    if task is None:
        raise ValueError("Task does not exist")
    confirmations = confirmed_confirmation_requests(task_id, action_kind)
    if not confirmations:
        raise PermissionError("No confirmed authorization exists for this action")
    confirmation = confirmations[0]
    adapter = registry.find(action_kind)
    if adapter is None:
        return AdapterExecutionResult(
            adapter_id="unconfigured",
            status="not_configured",
            summary=f"没有已配置的 {action_kind} 适配器；不会执行或伪造外部结果。",
            evidence={"reason": "adapter_not_configured"},
        )
    request = AdapterExecutionRequest(
        task_id=task_id,
        action_kind=action_kind,
        requested_goal=task["user_request"],
        confirmed_request_id=confirmation["id"],
        plan=json.loads(confirmation["plan_json"]),
    )
    return adapter.execute(request)
