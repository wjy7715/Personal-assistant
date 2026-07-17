"""Text-document summary specialist; file reading is delegated to an upload adapter."""

from __future__ import annotations

from .contracts import SpecialistRequest, SpecialistResult
from .text_processing import action_candidates, concise_summary, links_in_text, nonempty_lines


class DocumentSummarySpecialist:
    name = "document_summary"

    def can_handle(self, request: SpecialistRequest) -> bool:
        goal = request.goal.casefold()
        return any(word in goal for word in ("文档总结", "文档摘要", "总结这篇", "摘要", "summarize"))

    def execute(self, request: SpecialistRequest) -> SpecialistResult:
        text = request.text.strip()
        if not text:
            raise ValueError("文本摘要需要用户提供要总结的文本。")
        lines = nonempty_lines(text)
        sections = {
            "核心内容": [concise_summary(text, limit=4)],
            "行动项候选": action_candidates(lines) or ["文本中未识别到明确的行动项。"],
            "引用链接": links_in_text(text) or ["文本中未发现链接。"],
        }
        return SpecialistResult(
            specialist=self.name,
            title=request.context.get("title", "文本摘要"),
            summary=(
                "已对你主动上传的文本文件做只读整理；原始文件字节不会被保存。"
                if request.context.get("source") == "user_upload"
                else "已对提供的文本做只读整理；当前不读取本地文件或云文档。"
            ),
            sections=sections,
            warnings=("摘要保留原文线索，不代表对原文事实的独立验证。",),
        )
