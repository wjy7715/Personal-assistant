"""Meeting-minutes specialist for text explicitly supplied by the user."""

from __future__ import annotations

from .contracts import SpecialistRequest, SpecialistResult
from .text_processing import (
    concise_summary,
    content_after_instruction,
    decision_candidates,
    input_statistics,
    meaningful_lines,
    nonempty_lines,
    parse_lines,
    participant_summary,
    question_candidates,
    structured_actions,
    matching_lines,
)


class MeetingMinutesSpecialist:
    name = "meeting_minutes"

    def can_handle(self, request: SpecialistRequest) -> bool:
        goal = request.goal.casefold()
        return any(word in goal for word in ("会议纪要", "会议总结", "会议记录", "minutes"))

    def execute(self, request: SpecialistRequest) -> SpecialistResult:
        text = content_after_instruction(
            request.text,
            ("会议纪要", "会议总结", "会议记录", "整理会议", "总结会议", "minutes"),
        )
        if not text:
            return SpecialistResult(
                specialist=self.name,
                title="需要会议内容",
                summary="请在指令后粘贴会议记录，例如“整理会议纪要：”后换行提供发言内容。",
                sections={"建议格式": ["张三：确认采用方案 A。", "李四：我负责周五前提交测试报告。", "待确认：上线时间是否调整？"]},
                warnings=("当前没有收到可分析的会议正文，因此没有生成或猜测纪要。",),
            )
        parsed = parse_lines(nonempty_lines(text))
        meaningful = meaningful_lines(parsed)
        source_lines = [item.raw for item in meaningful]
        content_lines = [item.content for item in meaningful]
        summary_text = "\n".join(content_lines)
        sections = {
            "会议范围": [participant_summary(parsed), input_statistics(parsed, meaningful)],
            "核心摘要": [concise_summary(summary_text)],
            "明确决定": decision_candidates(source_lines) or ["文本中未识别到明确决定；没有把讨论意见当成结论。"],
            "行动项": structured_actions(meaningful) or ["文本中未识别到明确行动项。"],
            "风险与依赖": matching_lines(source_lines, ("风险", "依赖", "阻塞", "延期", "冲突")) or ["文本中未识别到明确风险或依赖。"],
            "未决问题": question_candidates(source_lines) or ["文本中未识别到明确的未决问题。"],
        }
        return SpecialistResult(
            specialist=self.name,
            title=request.context.get("title", "会议纪要草稿"),
            summary="已按“事实摘要—决定—行动项—风险—未决问题”整理；未明确的负责人和截止时间保持未明确。",
            sections=sections,
            warnings=("仅分析本次提供的文本，未连接日历、录音或外部消息。", "行动项不会自动创建日历或发送给参会人。"),
        )
