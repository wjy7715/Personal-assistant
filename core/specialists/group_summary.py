"""Group-message summary specialist for pasted exports or selected messages."""

from __future__ import annotations

from .contracts import SpecialistRequest, SpecialistResult
from .text_processing import (
    concise_summary,
    content_after_instruction,
    contextual_links,
    important_candidates,
    input_statistics,
    meaningful_lines,
    nonempty_lines,
    parse_lines,
    participant_summary,
    reply_candidates,
    structured_actions,
)


class GroupSummarySpecialist:
    name = "group_message_summary"

    def can_handle(self, request: SpecialistRequest) -> bool:
        goal = request.goal.casefold()
        return any(word in goal for word in ("群消息", "群聊", "群总结", "群摘要", "group summary"))

    def execute(self, request: SpecialistRequest) -> SpecialistResult:
        text = content_after_instruction(
            request.text,
            ("群消息", "群聊", "群总结", "群摘要", "总结以下", "group summary"),
        )
        if not text:
            return SpecialistResult(
                specialist=self.name,
                title="需要群消息内容",
                summary="请复制需要分析的群聊片段，并放在“总结群消息：”之后。",
                sections={"建议格式": ["张三：重要通知，周五截止报名。", "李四：请小王确认名单。", "小王：收到。"]},
                warnings=("公众号无法自动读取其他微信群历史；当前没有收到可分析正文。",),
            )
        parsed = parse_lines(nonempty_lines(text))
        meaningful = meaningful_lines(parsed)
        source_lines = [item.raw for item in meaningful]
        content_text = "\n".join(item.content for item in meaningful)
        sections = {
            "群聊范围": [participant_summary(parsed), input_statistics(parsed, meaningful)],
            "内容概览": [concise_summary(content_text)],
            "重要通知": important_candidates(source_lines) or ["未从文本中识别到明确的重要通知。"],
            "待办事项": structured_actions(meaningful) or ["未从文本中识别到明确待办。"],
            "待回复/待确认": reply_candidates(meaningful) or ["未识别到明确要求回复或确认的消息。"],
            "链接与上下文": contextual_links(meaningful) or ["文本中未发现链接。"],
        }
        return SpecialistResult(
            specialist=self.name,
            title=request.context.get("title", "群消息摘要"),
            summary="已过滤“收到/好的”等简短确认，并按重要通知、待办、待回复和链接上下文整理。",
            sections=sections,
            warnings=("仅基于你粘贴的内容生成，不读取或监控任何真实群聊。", "重要性和待回复项为规则识别候选，请在采取行动前核对。"),
        )
