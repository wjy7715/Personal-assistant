"""Decision-support specialist that exposes criteria and unknowns."""

from __future__ import annotations

import re

from .contracts import SpecialistRequest, SpecialistResult
from .text_processing import nonempty_lines, unique

_OPTION_PATTERN = re.compile(r"(?:^|\s)([A-Za-z][A-Za-z0-9 _-]{0,40})\s*(?:vs\.?|VS\.?|对比|还是)\s*([A-Za-z][A-Za-z0-9 _-]{0,40})(?:$|\s)")
_CRITERIA = ("预算", "价格", "时间", "性能", "风险", "维护", "隐私", "易用", "稳定", "学习成本")


class DecisionSupportSpecialist:
    name = "decision_support"

    def can_handle(self, request: SpecialistRequest) -> bool:
        goal = request.goal.casefold()
        return any(word in goal for word in ("帮我决策", "决策", "怎么选", "选择哪个", "方案对比", "选哪个"))

    def execute(self, request: SpecialistRequest) -> SpecialistResult:
        text = request.text.strip() or request.goal.strip()
        if not text:
            raise ValueError("决策支持需要提供选项或背景信息。")
        lines = nonempty_lines(text)
        match = _OPTION_PATTERN.search(text)
        options = [match.group(1).strip(), match.group(2).strip()] if match else []
        labelled = [line for line in lines if line.startswith(("A", "B", "方案", "选项", "- "))]
        options = unique(options + labelled, limit=6)
        criteria = [criterion for criterion in _CRITERIA if criterion in text]
        return SpecialistResult(
            specialist=self.name,
            title=request.context.get("title", "决策比较草稿"),
            summary="已整理你提供的选项和判断依据；不会把未提供的信息当作事实。",
            sections={
                "选项": options or ["未可靠识别选项，请按“方案 A：… / 方案 B：…”补充。"],
                "已给出的判断依据": criteria or ["未识别到明确标准，请补充预算、时间、风险或优先级。"],
                "需要补充/核验": ["列出每个选项的成本、收益、风险和不可逆后果。", "若涉及购买、签约、付款或对外发送，选择后仍需单独确认。"],
            },
            warnings=("这是决策框架，不构成投资、法律、医疗或其他专业意见。",),
            mode="draft",
        )
