"""Configuration for the official WeChat test-account callback.

Secrets stay in the process environment.  They are intentionally not stored in
SQLite and no status function returns their values.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Mapping


def _enabled(value: str) -> bool:
    return value.strip().casefold() in {"1", "true", "yes", "on"}


def token_is_valid(token: str) -> bool:
    """WeChat server configuration accepts 3–32 ASCII letters or digits."""
    return bool(re.fullmatch(r"[A-Za-z0-9]{3,32}", token))


@dataclass(frozen=True)
class WeChatOfficialSettings:
    mode: str
    token: str
    bootstrap_code: str
    auto_reply_enabled: bool
    test_mode: bool
    app_id: str = ""
    app_secret: str = ""
    task_timeout_seconds: float = 4.0
    max_messages_per_minute: int = 12

    @property
    def configured(self) -> bool:
        return self.mode == "configured" and token_is_valid(self.token)

    @property
    def active_push_configured(self) -> bool:
        return self.auto_reply_enabled and bool(self.app_id and self.app_secret)

    @classmethod
    def from_environment(cls, environment: Mapping[str, str] | None = None) -> "WeChatOfficialSettings":
        env = os.environ if environment is None else environment
        mode = env.get("ASSISTANT_WECHAT_OFFICIAL_ADAPTER", "disabled").strip().casefold()
        if mode not in {"disabled", "configured"}:
            mode = "disabled"
        return cls(
            mode=mode,
            token=env.get("WECHAT_OFFICIAL_TOKEN", "").strip(),
            bootstrap_code=env.get("WECHAT_OFFICIAL_BOOTSTRAP_CODE", "").strip(),
            auto_reply_enabled=_enabled(env.get("WECHAT_OFFICIAL_AUTO_REPLY_ENABLED", "false")),
            test_mode=_enabled(env.get("WECHAT_OFFICIAL_TEST_MODE", "false")),
            app_id=env.get("WECHAT_OFFICIAL_APP_ID", "").strip(),
            app_secret=env.get("WECHAT_OFFICIAL_APP_SECRET", "").strip(),
        )
