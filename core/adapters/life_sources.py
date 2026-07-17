"""Replaceable, read-only life-data adapters."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from typing import Callable

import httpx

from .public_page import read_public_page
from ..database import recent_inbox_items, recent_personal_tasks


@dataclass(frozen=True)
class LifeObservation:
    kind: str
    summary: str
    fingerprint: str
    source: str
    observed_at: str


def _observation(kind: str, summary: str, source: str) -> LifeObservation:
    fingerprint = hashlib.sha256(summary.casefold().encode("utf-8")).hexdigest()
    return LifeObservation(kind, summary, fingerprint, source, datetime.now(timezone.utc).isoformat())


WEATHER_CODES = {
    0: "晴", 1: "大致晴", 2: "局部多云", 3: "阴", 45: "雾", 48: "雾凇",
    51: "小毛毛雨", 53: "毛毛雨", 55: "强毛毛雨", 61: "小雨", 63: "中雨", 65: "大雨",
    71: "小雪", 73: "中雪", 75: "大雪", 80: "阵雨", 81: "较强阵雨", 82: "强阵雨",
    95: "雷暴", 96: "雷暴伴冰雹", 99: "强雷暴伴冰雹",
}


def read_weather(location: str, client: httpx.Client | None = None) -> LifeObservation:
    owned = client is None
    current = client or httpx.Client(timeout=8)
    try:
        geocoding = current.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": location.strip(), "count": 1, "language": "zh", "format": "json"},
        )
        geocoding.raise_for_status()
        results = geocoding.json().get("results") or []
        if not results:
            raise ValueError("没有找到这个地点")
        place = results[0]
        forecast = current.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": place["latitude"], "longitude": place["longitude"],
                "current": "temperature_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m",
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "forecast_days": 2, "timezone": "Asia/Shanghai",
            },
        )
        forecast.raise_for_status()
        data = forecast.json()
        current_weather = data["current"]
        daily = data["daily"]
        name = "，".join(filter(None, [str(place.get("name", "")), str(place.get("admin1", "")), str(place.get("country", ""))]))
        summary = (
            f"{name}：{WEATHER_CODES.get(int(current_weather['weather_code']), '天气代码 '+str(current_weather['weather_code']))}，"
            f"{current_weather['temperature_2m']}°C，体感 {current_weather['apparent_temperature']}°C，"
            f"风速 {current_weather['wind_speed_10m']} km/h；今日 {daily['temperature_2m_min'][0]}–"
            f"{daily['temperature_2m_max'][0]}°C，最高降水概率 {daily['precipitation_probability_max'][0]}%。"
        )
        return _observation("weather", summary, "Open-Meteo")
    finally:
        if owned:
            current.close()


def read_public_signal(kind: str, url: str, label: str = "") -> LifeObservation:
    if kind not in {"courier", "commute", "price", "inventory"}:
        raise ValueError("Unsupported public signal kind")
    page = read_public_page(url)
    text = " ".join(page.text.split())
    if kind == "price":
        values = re.findall(r"(?:¥|￥|\$|USD\s*|CNY\s*)\s*\d+(?:[.,]\d{1,2})?", text, re.I)
        detail = "；".join(values[:5]) if values else "未可靠识别价格，请打开来源核对"
    elif kind == "inventory":
        matches = re.findall(r"[^。；]{0,30}(?:有货|现货|缺货|售罄|库存|in stock|out of stock)[^。；]{0,30}", text, re.I)
        detail = "；".join(matches[:3]) if matches else "未可靠识别库存状态，请打开来源核对"
    elif kind == "courier":
        matches = re.findall(r"[^。；]{0,40}(?:已签收|派送中|运输中|已揽收|到达|delivered|out for delivery|in transit)[^。；]{0,40}", text, re.I)
        detail = "；".join(matches[-3:]) if matches else "未可靠识别物流状态，请打开来源核对"
    else:
        matches = re.findall(r"\d+\s*(?:分钟|小时|mins?|minutes?|hours?)", text, re.I)
        detail = "；".join(matches[:5]) if matches else "未可靠识别通勤时长，请打开来源核对"
    title = label.strip() or page.title or kind
    return _observation(kind, f"{title}：{detail}", page.final_url)


def read_due_items(sender_id: str) -> LifeObservation:
    now = datetime.now(timezone.utc)
    rows = [row for row in recent_personal_tasks(sender_id, 100) if row["status"] == "active" and row.get("due_at")]
    rows.sort(key=lambda row: row["due_at"])
    relevant = [row for row in rows if datetime.fromisoformat(row["due_at"]) >= now][:10]
    inbox_candidates = []
    for item in recent_inbox_items(sender_id, 50):
        try:
            signals = json.loads(item.get("signals") or "[]")
        except json.JSONDecodeError:
            signals = []
        if any("付款/票据" in str(signal) or "截止时间" in str(signal) for signal in signals):
            inbox_candidates.append(f"{item['short_code']} {item['subject']}")
    parts = []
    if relevant:
        parts.append(
            "未来任务：" + "；".join(
                f"{row['short_code']} {row['title']}（{datetime.fromisoformat(row['due_at']).astimezone(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M')} 北京时间）"
                for row in relevant
            )
        )
    if inbox_candidates:
        parts.append("邮件账单/到期候选：" + "；".join(inbox_candidates[:10]))
    summary = "；".join(parts) if parts else "本系统任务中心和已读取邮件中没有发现未来账单或到期事项。"
    return _observation("due", summary, "本机任务中心和已读取邮件")


def read_life_source(kind: str, config_json: str, sender_id: str) -> LifeObservation:
    config = json.loads(config_json)
    if kind == "weather":
        return read_weather(str(config["location"]))
    if kind == "due":
        return read_due_items(sender_id)
    return read_public_signal(kind, str(config["url"]), str(config.get("label", "")))
