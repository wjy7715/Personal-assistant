"""Safe configuration boundary for future real external adapters.

Secrets are read only from process environment and are never returned in status
objects, persisted to SQLite, or rendered in the UI.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class AdapterConfigurationStatus:
    adapter_id: str
    label: str
    status: str
    message: str


_SPECS = (
    ("email", "邮件", "ASSISTANT_EMAIL_ADAPTER", "ASSISTANT_EMAIL_AUTH_CODE"),
    ("calendar", "日历", "ASSISTANT_CALENDAR_ADAPTER", "ASSISTANT_CALENDAR_API_KEY"),
    ("wechat", "微信", "ASSISTANT_WECHAT_ADAPTER", "ASSISTANT_WECHAT_API_KEY"),
    ("wechat_official_test", "公众号测试号", "ASSISTANT_WECHAT_OFFICIAL_ADAPTER", "WECHAT_OFFICIAL_TOKEN"),
    ("file_write", "文件写入", "ASSISTANT_FILE_WRITE_ADAPTER", None),
    ("payment", "支付", "ASSISTANT_PAYMENT_ADAPTER", "ASSISTANT_PAYMENT_API_KEY"),
)


def adapter_configuration_status(environment: Mapping[str, str] | None = None) -> list[AdapterConfigurationStatus]:
    """Report safe configuration state without exposing values or enabling adapters."""
    env = os.environ if environment is None else environment
    statuses: list[AdapterConfigurationStatus] = []
    for adapter_id, label, mode_key, secret_key in _SPECS:
        mode = env.get(mode_key, "disabled").strip().casefold()
        if mode in {"", "disabled"}:
            statuses.append(AdapterConfigurationStatus(adapter_id, label, "disabled", "默认禁用，未连接外部账户。"))
        elif mode != "configured":
            statuses.append(AdapterConfigurationStatus(adapter_id, label, "invalid", "配置模式无效；仅允许 disabled 或 configured。"))
        elif secret_key and not env.get(secret_key, "").strip():
            statuses.append(AdapterConfigurationStatus(adapter_id, label, "incomplete", "已请求配置，但缺少所需凭据。"))
        elif adapter_id == "email" and not env.get("ASSISTANT_EMAIL_ADDRESS", "").strip():
            statuses.append(AdapterConfigurationStatus(adapter_id, label, "incomplete", "已请求配置，但缺少发件邮箱地址。"))
        elif adapter_id == "email":
            statuses.append(AdapterConfigurationStatus(adapter_id, label, "ready", "QQ SMTP/IMAP 已配置；收件查询只读，发送仍必须先展示草稿并明确确认。"))
        else:
            statuses.append(AdapterConfigurationStatus(adapter_id, label, "not_implemented", "凭据配置存在，但真实适配器尚未实现或启用。"))
    return statuses
