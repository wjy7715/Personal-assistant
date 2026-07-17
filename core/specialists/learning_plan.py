"""Learning-plan specialist for user-supplied goals and constraints."""

from __future__ import annotations

from .contracts import SpecialistRequest, SpecialistResult
from .text_processing import concise_summary


class LearningPlanSpecialist:
    name = "learning_plan"

    def can_handle(self, request: SpecialistRequest) -> bool:
        goal = request.goal.casefold()
        return any(word in goal for word in ("学习计划", "学习路线", "怎么学习", "学习安排", "学习"))

    def execute(self, request: SpecialistRequest) -> SpecialistResult:
        text = request.text.strip() or request.goal.strip()
        if not text:
            raise ValueError("学习计划需要提供学习目标或可用时间。")
        return SpecialistResult(
            specialist=self.name,
            title=request.context.get("title", "学习计划草稿"),
            summary=f"学习目标/背景：{concise_summary(text, limit=2)}",
            sections={
                "建议阶段": ["明确一个可演示的成果，而非只设定阅读量。", "学习核心概念并完成最小练习。", "围绕真实小项目应用并复盘薄弱点。"],
                "节奏与反馈": ["把每次学习安排为短周期：输入、动手、记录疑问、回顾。", "每周产出一次可检查成果，再调整下一周范围。"],
                "待补充": ["可投入的每周时间、当前基础、截止日期和希望的成果形式。"],
            },
            warnings=("这是可调整的通用学习框架；资源选择和难度需要结合你的基础进一步确认。",),
            mode="draft",
        )
