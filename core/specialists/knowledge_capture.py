"""Personal-knowledge capture specialist that produces reviewable memory candidates."""

from __future__ import annotations

from .contracts import SpecialistRequest, SpecialistResult
from .text_processing import nonempty_lines, unique

_PREFERENCE_MARKERS = ("我喜欢", "我不喜欢", "我倾向", "优先", "偏好", "希望")
_FACT_MARKERS = ("我是", "我使用", "我的", "长期目标", "记住")


class KnowledgeCaptureSpecialist:
    name = "knowledge_capture"

    def can_handle(self, request: SpecialistRequest) -> bool:
        goal = request.goal.casefold()
        return any(word in goal for word in ("记住", "个人知识", "保存偏好", "我的偏好", "知识整理"))

    def execute(self, request: SpecialistRequest) -> SpecialistResult:
        text = request.text.strip()
        if not text:
            raise ValueError("个人知识整理需要用户提供希望记录的内容。")
        lines = nonempty_lines(text)
        preferences = unique([line for line in lines if any(marker in line for marker in _PREFERENCE_MARKERS)])
        facts = unique([line for line in lines if any(marker in line for marker in _FACT_MARKERS)])
        unclassified = unique([line for line in lines if line not in preferences and line not in facts])
        return SpecialistResult(
            specialist=self.name,
            title=request.context.get("title", "个人知识候选"),
            summary="已从本次文本生成待确认候选；本次不会自动写入长期记忆。",
            sections={
                "偏好候选": preferences or ["未识别到明确偏好候选。"],
                "事实/目标候选": facts or ["未识别到明确事实或目标候选。"],
                "待人工分类": unclassified or ["无。"],
            },
            warnings=("只有你明确确认的内容才应进入长期记忆；不要保存密码、密钥、身份证号等敏感信息。",),
            mode="draft",
        )
