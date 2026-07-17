"""Non-medical habit planning specialist."""

from __future__ import annotations

from .contracts import SpecialistRequest, SpecialistResult
from .text_processing import concise_summary


class WellnessHabitsSpecialist:
    name = "wellness_habits"

    def can_handle(self, request: SpecialistRequest) -> bool:
        goal = request.goal.casefold()
        return any(word in goal for word in ("健康习惯", "运动计划", "作息计划", "习惯计划", "健康计划"))

    def execute(self, request: SpecialistRequest) -> SpecialistResult:
        text = request.text.strip() or request.goal.strip()
        if not text:
            raise ValueError("健康习惯计划需要提供目标或当前情况。")
        return SpecialistResult(
            specialist=self.name,
            title=request.context.get("title", "健康习惯草稿"),
            summary=f"基于你提供的目标生成：{concise_summary(text, limit=1)}",
            sections={
                "低门槛起步": ["从每天一个可衡量的小动作开始，例如固定一次短时活动或睡前准备。", "连续记录 7 天，只记录完成与否，不把中断视为失败。"],
                "复盘方式": ["每周观察睡眠、精力和执行难度，再调整目标强度。", "出现疼痛、明显不适或长期情绪困扰时停止自行加量并咨询合格专业人士。"],
            },
            warnings=("不提供诊断、治疗或个体化医疗建议；紧急症状请及时联系医疗急救服务。",),
            mode="draft",
        )
