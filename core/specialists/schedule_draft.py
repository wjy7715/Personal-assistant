"""Schedule/reminder drafting specialist with no calendar adapter."""

from __future__ import annotations

import re

from .contracts import SpecialistRequest, SpecialistResult
from .text_processing import concise_summary, nonempty_lines

_DATE_PATTERN = re.compile(r"(?:20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}|今天|明天|后天|周[一二三四五六日天]|星期[一二三四五六日天])")
_TIME_PATTERN = re.compile(
    r"(?:(?:上午|下午|晚上|中午|凌晨)?\s*\d{1,2}(?:点|时)(?:半|\d{1,2}分)?|(?:[01]?\d|2[0-3])[:：][0-5]\d)"
)
_DURATION_PATTERN = re.compile(r"(?:持续|时长)\s*\d{1,3}(?:个)?\s*(?:分钟|小时)")


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(value.strip() for value in values if value.strip()))


class ScheduleDraftSpecialist:
    name = "schedule_draft"

    def can_handle(self, request: SpecialistRequest) -> bool:
        goal = request.goal.casefold()
        return any(word in goal for word in ("日程", "提醒", "日历", "安排会议", "安排时间"))

    def execute(self, request: SpecialistRequest) -> SpecialistResult:
        text = request.text.strip() or request.goal.strip()
        if not text:
            raise ValueError("日程草稿需要提供事项或时间信息。")
        dates = _unique(_DATE_PATTERN.findall(text))
        times = _unique(_TIME_PATTERN.findall(text))
        durations = _unique(_DURATION_PATTERN.findall(text))
        lines = nonempty_lines(text)
        event_line = next((line for line in lines if _TIME_PATTERN.search(line)), lines[0])
        event_line = re.sub(r"^[^：:\n]{1,20}[：:]\s*", "", event_line).strip()
        schedule_fields = [
            f"事项：{concise_summary(event_line, limit=1)}",
            f"日期候选：{'、'.join(dates) if dates else '未提供，请补充具体日期或相对日期。'}",
            f"开始时间候选：{'、'.join(times) if times else '未提供，请补充开始时间。'}",
            f"时长候选：{'、'.join(durations) if durations else '未提供，请补充时长或结束时间。'}",
            "地点/会议链接：未从文本中可靠提取，请人工补充。",
        ]
        return SpecialistResult(
            specialist=self.name,
            title=request.context.get("title", "日程/提醒草稿"),
            summary="已生成待确认的日程字段；没有连接或创建任何外部日历与提醒。",
            sections={
                "草稿字段": schedule_fields,
                "执行前需要确认": ["确认标题、准确日期、时区、开始/结束时间和提醒方式。", "确认后仍需由日历适配器执行并记录审计。"],
            },
            warnings=("相对日期需要结合当前日期人工确认，避免错误创建日程。",),
            mode="draft",
        )
