"""Confirmation-gated life monitoring domain service."""

from __future__ import annotations

import json
import re
import secrets
from datetime import datetime
from zoneinfo import ZoneInfo

from .adapters.life_sources import read_due_items, read_public_signal, read_weather
from .database import (
    activate_life_monitor,
    cancel_life_monitor,
    complete_task,
    create_confirmation_request,
    create_life_monitor_draft,
    create_task,
    life_monitor_by_code,
    life_monitors_for_sender,
    record_task_event,
    sender_storage_hash,
)

LIFE_MONITOR_CREATE_ACTION = "life_monitor_create"
KIND_LABELS = {"weather": "天气", "courier": "快递", "commute": "通勤", "price": "价格", "inventory": "库存", "due": "账单/到期事项"}


def weather_query(location: str) -> str:
    observation = read_weather(location)
    return f"## 天气查询\n\n{observation.summary}\n\n来源：Open-Meteo；只读查询，天气预报可能变化。"


def due_query(sender_id: str) -> str:
    return read_due_items(sender_id).summary + "\n仅包含本系统任务中心和已读取邮件候选，不包含银行、电商或其他应用账户。"


def public_signal_query(kind: str, url: str, label: str = "") -> str:
    observation = read_public_signal(kind, url, label)
    return f"{KIND_LABELS[kind]}只读查询：\n{observation.summary}\n来源：{observation.source}\n未登录、未点击、未购买或提交。"


def prepare_life_monitor(kind: str, config: dict, sender_id: str, interval_minutes: int = 360) -> dict:
    if kind not in KIND_LABELS:
        raise ValueError("不支持的监控类型")
    interval_minutes = max(30, min(interval_minutes, 10080))
    target = str(config.get("location") or config.get("label") or config.get("url") or "本系统到期事项")
    task_id = create_task("life_monitor_create", f"创建{KIND_LABELS[kind]}监控：{target}", "external", "awaiting_confirmation")
    monitor = create_life_monitor_draft(sender_id, task_id, kind, f"{KIND_LABELS[kind]}｜{target}", json.dumps(config, ensure_ascii=False), interval_minutes)
    plan = {"sender_hash": sender_storage_hash(sender_id), "monitor_code": monitor["short_code"]}
    code = f"CONFIRM-{secrets.token_hex(4).upper()}"
    request_id = create_confirmation_request(task_id, LIFE_MONITOR_CREATE_ACTION, json.dumps(plan, ensure_ascii=False), code)
    record_task_event(task_id, "awaiting_confirmation", f"生活监控 {monitor['short_code']} 等待确认请求 #{request_id}。")
    response = (
        f"生活监控草稿（尚未启用）\n{monitor['short_code']}｜{monitor['title']}\n"
        f"频率：每 {interval_minutes} 分钟检查一次；只在状态变化时通知。\n\n"
        f"确认启用请发送：\n确认 {code}\n\n不会自动付款、购买或续费。"
    )
    return {"task_id": task_id, "response": response}


def authorize_life_monitor(task_id: int, sender_id: str) -> str:
    monitor = activate_life_monitor(task_id, sender_id)
    if not monitor:
        raise ValueError("监控不存在、不属于当前用户或已被处理")
    response = f"生活监控 {monitor['short_code']} 已启用；首次检查建立基线，后续只在状态变化时通知。"
    complete_task(task_id, response)
    record_task_event(task_id, "completed", response)
    return response


def life_monitor_list(sender_id: str) -> str:
    rows = life_monitors_for_sender(sender_id)
    if not rows:
        return "还没有生活监控。可发送“监控天气 北京”。"
    labels = {"draft": "等待确认", "active": "运行中", "checking": "检查中", "failed": "已暂停/失败", "cancelled": "已取消"}
    return "生活监控：\n" + "\n".join(
        f"{row['short_code']}｜{row['title']}｜{labels.get(row['status'], row['status'])}｜每 {row['interval_minutes']} 分钟"
        for row in rows
    )


def life_monitor_status(short_code: str, sender_id: str) -> str:
    row = life_monitor_by_code(short_code, sender_id)
    if not row:
        return f"没有找到属于你的生活监控 {short_code.upper()}。"
    labels = {"draft": "等待确认", "active": "运行中", "checking": "检查中", "failed": "已暂停/失败", "cancelled": "已取消"}
    try:
        next_check = datetime.fromisoformat(row["next_check_at"]).astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        next_check = "时间无效"
    return (
        f"生活监控 {row['short_code']}\n状态：{labels.get(row['status'], row['status'])}\n类型：{KIND_LABELS.get(row['kind'], row['kind'])}"
        f"\n频率：每 {row['interval_minutes']} 分钟\n最近结果：{row['last_summary'] or '尚未建立基线'}"
        f"\n连续失败：{row['consecutive_failures']}\n下次检查：{next_check}（北京时间）"
    )


def cancel_monitor(short_code: str, sender_id: str) -> str:
    if not cancel_life_monitor(short_code, sender_id):
        return f"生活监控 {short_code.upper()} 不存在或当前无法取消。"
    return f"生活监控 {short_code.upper()} 已取消，不会继续查询或通知。"
