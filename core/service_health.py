"""Local/free-environment health checks with no secret values in output."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from .config import DATA_DIR
from .database import publish_event


STATUS_PATH = DATA_DIR / "service_status.json"
TUNNEL_STATE_PATH = DATA_DIR / "tunnel_state.json"
TUNNEL_URL_PATTERN = re.compile(r"^https://[a-z0-9-]+\.trycloudflare\.com$")
REMINDER_WORKER_PID_PATH = DATA_DIR / "reminder-worker.pid"


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def _write_json(path: Path, payload: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def register_tunnel_url(url: str) -> dict:
    normalized = url.strip().rstrip("/")
    if not TUNNEL_URL_PATTERN.fullmatch(normalized):
        raise ValueError("Invalid Cloudflare quick-tunnel URL")
    previous = _read_json(TUNNEL_STATE_PATH)
    old_url = str(previous.get("current_url") or "")
    changed = bool(old_url and old_url != normalized)
    now = datetime.now(timezone.utc).isoformat()
    state = {
        "current_url": normalized,
        "previous_url": old_url if changed else str(previous.get("previous_url") or ""),
        "changed": changed,
        "changed_at": now if changed else str(previous.get("changed_at") or ""),
        "backend_update_required": changed,
        "updated_at": now,
    }
    _write_json(TUNNEL_STATE_PATH, state)
    if changed:
        publish_event(
            "service_monitor",
            "tunnel_url_changed",
            "warning",
            "微信临时公网 URL 已变化",
            f"请将测试号回调更新为 {normalized}/wechat/official/callback，然后重新提交验证。",
            f"tunnel_url_changed:{hashlib.sha256(normalized.encode()).hexdigest()[:16]}",
        )
    return state


def acknowledge_tunnel_update() -> None:
    state = _read_json(TUNNEL_STATE_PATH)
    if not state:
        return
    state["changed"] = False
    state["backend_update_required"] = False
    state["acknowledged_at"] = datetime.now(timezone.utc).isoformat()
    _write_json(TUNNEL_STATE_PATH, state)


def _probe(url: str, timeout: float = 4.0) -> tuple[str, str]:
    started = time.monotonic()
    try:
        response = httpx.get(url, timeout=timeout, follow_redirects=True)
        latency = int((time.monotonic() - started) * 1000)
        if response.status_code == 200:
            return "ready", f"HTTP 200 · {latency} ms"
        return "down", f"HTTP {response.status_code}"
    except Exception as exc:
        return "down", type(exc).__name__


def _probe_signed_callback(base_url: str) -> tuple[str, str]:
    token = os.environ.get("WECHAT_OFFICIAL_TOKEN", "")
    if not base_url or not token:
        return "unconfigured", "缺少临时 URL 或本机 Token"
    timestamp = str(int(time.time()))
    nonce = "healthcheck"
    echo = "ready"
    signature = hashlib.sha1("".join(sorted((token, timestamp, nonce))).encode()).hexdigest()
    url = f"{base_url}/wechat/official/callback"
    try:
        response = httpx.get(
            url,
            params={"signature": signature, "timestamp": timestamp, "nonce": nonce, "echostr": echo},
            timeout=6,
        )
        return ("ready", "签名回调正常") if response.status_code == 200 and response.text == echo else (
            "down",
            f"签名回调异常：HTTP {response.status_code}",
        )
    except Exception as exc:
        return "down", type(exc).__name__


def _probe_pid_file(path: Path) -> tuple[str, str]:
    try:
        process_id = int(path.read_text(encoding="utf-8").strip())
        if os.name == "nt":
            import ctypes

            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, process_id)
            if not handle:
                raise OSError("process not found")
            ctypes.windll.kernel32.CloseHandle(handle)
        else:
            os.kill(process_id, 0)
        return "ready", f"后台进程 {process_id} 正常"
    except (FileNotFoundError, ValueError, OSError, SystemError):
        return "down", "后台提醒进程未运行"


def build_service_snapshot() -> dict:
    tunnel = _read_json(TUNNEL_STATE_PATH)
    public_url = str(tunnel.get("current_url") or "")
    web_status, web_detail = _probe("http://127.0.0.1:8501/")
    callback_status, callback_detail = _probe("http://127.0.0.1:8787/healthz")
    public_status, public_detail = _probe_signed_callback(public_url)
    reminder_status, reminder_detail = _probe_pid_file(REMINDER_WORKER_PID_PATH)
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "components": {
            "web": {"label": "网页", "status": web_status, "detail": web_detail},
            "wechat_callback": {"label": "微信本地回调", "status": callback_status, "detail": callback_detail},
            "public_tunnel": {"label": "微信公网回调", "status": public_status, "detail": public_detail},
            "reminder_worker": {"label": "提醒后台", "status": reminder_status, "detail": reminder_detail},
        },
        "tunnel": tunnel,
    }


def monitor_once() -> dict:
    previous = _read_json(STATUS_PATH)
    snapshot = build_service_snapshot()
    previous_components = previous.get("components") or {}
    for name, component in snapshot["components"].items():
        old_status = (previous_components.get(name) or {}).get("status")
        new_status = component["status"]
        if old_status and old_status != new_status:
            severity = "warning" if new_status == "down" else "info"
            publish_event(
                "service_monitor",
                "service_status_changed",
                severity,
                f"{component['label']}状态变为 {new_status}",
                component["detail"],
                f"service_status:{name}:{new_status}:{int(time.time())}",
            )
    _write_json(STATUS_PATH, snapshot)
    return snapshot


def latest_service_snapshot() -> dict:
    return _read_json(STATUS_PATH) or build_service_snapshot()
