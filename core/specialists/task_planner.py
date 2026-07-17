"""Task-planning specialist that proposes a reversible execution outline."""

from __future__ import annotations

from .contracts import SpecialistRequest, SpecialistResult
from .text_processing import action_candidates, nonempty_lines

_WRITE_SIGNALS = ("发送", "付款", "支付", "删除", "创建日历", "提交", "发布", "移动文件", "重命名")


class TaskPlannerSpecialist:
    name = "task_planner"

    def can_handle(self, request: SpecialistRequest) -> bool:
        goal = request.goal.casefold()
        return any(word in goal for word in ("任务规划", "拆分任务", "制定计划", "怎么做", "执行计划", "规划一下"))

    def execute(self, request: SpecialistRequest) -> SpecialistResult:
        goal = request.goal.strip()
        if not goal:
            raise ValueError("任务规划需要一个明确的目标。")
        supplied_actions = action_candidates(nonempty_lines(request.text))
        steps = supplied_actions or [
            "确认目标的完成标准、截止时间和可用资源。",
            "收集完成该目标所需的信息或材料。",
            "先完成可逆、只读或草稿步骤，再核对结果。",
        ]
        confirmation = [
            "当前计划只生成草稿；尚未调用外部系统。",
            "若后续包含发送、付款、删除、创建日历、发布或文件移动，必须在执行前展示具体计划并取得明确确认。",
        ]
        if any(signal in goal.casefold() for signal in _WRITE_SIGNALS):
            confirmation.insert(0, "目标包含潜在外部写操作：本次仅保留为待确认步骤。")
        return SpecialistResult(
            specialist=self.name,
            title=request.context.get("title", "任务执行计划草稿"),
            summary=f"目标：{goal}",
            sections={"建议步骤": steps, "确认与风险点": confirmation},
            warnings=("步骤由本地规则生成；依赖、成本和外部权限需要在执行前补充核验。",),
            mode="draft",
        )
