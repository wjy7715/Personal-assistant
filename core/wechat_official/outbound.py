"""Official customer-service delivery for completed, slow-running tasks."""

from __future__ import annotations

import time

import httpx

from ..database import is_channel_sender_authorized
from .service import CHANNEL
from .config import WeChatOfficialSettings
from .text import split_utf8_text


class WeChatCustomerServiceNotifier:
    """Use the official API only after the owner explicitly enables auto replies."""

    def __init__(self, settings: WeChatOfficialSettings) -> None:
        self.settings = settings
        self._access_token = ""
        self._expires_at = 0.0

    @property
    def available(self) -> bool:
        return self.settings.active_push_configured

    def _get_access_token(self) -> str:
        if self._access_token and time.monotonic() < self._expires_at:
            return self._access_token
        response = httpx.get(
            "https://api.weixin.qq.com/cgi-bin/token",
            params={
                "grant_type": "client_credential",
                "appid": self.settings.app_id,
                "secret": self.settings.app_secret,
            },
            timeout=10.0,
        )
        response.raise_for_status()
        payload = response.json()
        token = str(payload.get("access_token") or "")
        if not token:
            raise RuntimeError("WeChat access token request failed")
        self._access_token = token
        self._expires_at = time.monotonic() + max(60, int(payload.get("expires_in", 7200)) - 120)
        return token

    def send_text(self, open_id: str, content: str) -> bool:
        if not self.available:
            return False
        access_token = self._get_access_token()
        for chunk in split_utf8_text(content):
            response = httpx.post(
                "https://api.weixin.qq.com/cgi-bin/message/custom/send",
                params={"access_token": access_token},
                json={"touser": open_id, "msgtype": "text", "text": {"content": chunk}},
                timeout=10.0,
            )
            response.raise_for_status()
            payload = response.json()
            if payload.get("errcode", 0) != 0:
                raise RuntimeError(f"WeChat customer-service message rejected: {payload.get('errcode', 'unknown')}")
        return True

    def authorized_open_id(self) -> str | None:
        """Resolve an already-authorized owner without persisting raw OpenIDs."""
        if not self.available:
            return None
        next_open_id = ""
        for _ in range(5):
            response = httpx.get(
                "https://api.weixin.qq.com/cgi-bin/user/get",
                params={"access_token": self._get_access_token(), "next_openid": next_open_id},
                timeout=10.0,
            )
            response.raise_for_status()
            payload = response.json()
            if payload.get("errcode", 0) != 0:
                raise RuntimeError(f"WeChat follower lookup rejected: {payload.get('errcode', 'unknown')}")
            for open_id in (payload.get("data") or {}).get("openid") or []:
                if is_channel_sender_authorized(CHANNEL, str(open_id)):
                    return str(open_id)
            next_open_id = str(payload.get("next_openid") or "")
            if not next_open_id:
                break
        return None
