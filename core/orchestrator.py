"""General task entrypoint that routes work to specialist workers."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace

from .database import (
    complete_task,
    create_coordination_step,
    create_task,
    fail_task,
    publish_event,
    record_task_event,
    update_coordination_step,
)
from .comparison import repository_names_from_text
from .email_inbox_service import run_inbox_summary
from .browser_service import is_form_draft_request, prepare_public_form_draft, run_public_page_task
from .specialists import (
    DocumentSummarySpecialist,
    DecisionSupportSpecialist,
    FileOrganizationSpecialist,
    GroupSummarySpecialist,
    KnowledgeCaptureSpecialist,
    LearningPlanSpecialist,
    MeetingMinutesSpecialist,
    ScheduleDraftSpecialist,
    SpecialistRequest,
    TaskPlannerSpecialist,
    WellnessHabitsSpecialist,
)
from .tasks import (
    prepare_external_action_task,
    prepare_file_operation_task,
    run_daily_recommendation_task,
    run_general_conversation_task,
    run_github_research_task,
    run_local_specialist_task,
    run_repository_comparison_task,
    run_web_research_task,
)

GITHUB_RESEARCH_SIGNALS = (
    "github", "repo", "仓库", "开源", "项目", "python", "自动化", "前端", "后端", "搜索", "查找", "比较", "关注",
)

WEB_RESEARCH_SIGNALS = (
    "联网搜索", "网页搜索", "网上搜索", "最新", "实时", "新闻", "资讯", "天气", "价格", "汇率", "股价", "比赛结果",
)

DAILY_RECOMMENDATION_SIGNALS = ("每日推荐", "今日推荐", "今天推荐", "每天推荐", "推荐三个 github", "推荐 3 个 github")


@dataclass(frozen=True)
class TaskSpec:
    goal: str
    entrypoint: str
    permission_level: str
    context: dict[str, str]
    complexity: str = "single_worker"
    plan: tuple[str, ...] = ()
    assigned_workers: tuple[str, ...] = ()


class GitHubResearchWorker:
    name = "github_research"

    def can_handle(self, spec: TaskSpec) -> bool:
        goal = spec.goal.lower()
        return any(signal in goal for signal in GITHUB_RESEARCH_SIGNALS)

    def execute(self, spec: TaskSpec) -> dict:
        return run_github_research_task(spec.goal)


class WebResearchWorker:
    name = "web_research"

    def can_handle(self, spec: TaskSpec) -> bool:
        goal = spec.goal.casefold()
        if "github" in goal:
            return False
        return any(signal in goal for signal in WEB_RESEARCH_SIGNALS)

    def execute(self, spec: TaskSpec) -> dict:
        return run_web_research_task(spec.goal)


class BrowserWorker:
    name = "browser_specialist"

    def can_handle(self, spec: TaskSpec) -> bool:
        goal = spec.goal.casefold()
        if "github.com/" in goal:
            return False
        return "http://" in goal or "https://" in goal

    def execute(self, spec: TaskSpec) -> dict:
        if is_form_draft_request(spec.goal):
            return prepare_public_form_draft(spec.goal)
        return run_public_page_task(spec.goal)


class DailyRecommendationWorker:
    name = "daily_github_recommendation"

    def can_handle(self, spec: TaskSpec) -> bool:
        goal = spec.goal.casefold()
        return any(signal in goal for signal in DAILY_RECOMMENDATION_SIGNALS)

    def execute(self, spec: TaskSpec) -> dict:
        return run_daily_recommendation_task(spec.goal)


class EmailInboxWorker:
    name = "email_inbox_summary"

    def can_handle(self, spec: TaskSpec) -> bool:
        goal = spec.goal.casefold()
        return any(signal in goal for signal in ("查看未读邮件", "查询未读邮件", "未读邮件摘要", "查看重要邮件", "查询重要邮件"))

    def execute(self, spec: TaskSpec) -> dict:
        mode = "important" if "重要邮件" in spec.goal else "unread"
        return run_inbox_summary(mode, sender_id=spec.context.get("sender_id", ""))


class RepositoryComparisonWorker:
    name = "repository_comparison"

    def can_handle(self, spec: TaskSpec) -> bool:
        comparison_words = ("对比", "比较", "compare", " vs ", "区别")
        return any(word in spec.goal.lower() for word in comparison_words) and len(repository_names_from_text(spec.goal)) >= 2

    def execute(self, spec: TaskSpec) -> dict:
        return run_repository_comparison_task(spec.goal)


class LocalTextSpecialistWorker:
    """Adapter that keeps text specialists isolated from orchestration and storage."""

    def __init__(self, specialist: object) -> None:
        self.specialist = specialist
        self.name = getattr(specialist, "name")

    def can_handle(self, spec: TaskSpec) -> bool:
        request = SpecialistRequest(goal=spec.goal, text=spec.context.get("text") or spec.goal, context=spec.context)
        return self.specialist.can_handle(request)

    def execute(self, spec: TaskSpec) -> dict:
        request = SpecialistRequest(goal=spec.goal, text=spec.context.get("text") or spec.goal, context=spec.context)
        return run_local_specialist_task(self.specialist, request)


WORKERS = (
    RepositoryComparisonWorker(),
    DailyRecommendationWorker(),
    EmailInboxWorker(),
    BrowserWorker(),
    WebResearchWorker(),
    LocalTextSpecialistWorker(MeetingMinutesSpecialist()),
    LocalTextSpecialistWorker(GroupSummarySpecialist()),
    LocalTextSpecialistWorker(DocumentSummarySpecialist()),
    LocalTextSpecialistWorker(TaskPlannerSpecialist()),
    LocalTextSpecialistWorker(ScheduleDraftSpecialist()),
    LocalTextSpecialistWorker(KnowledgeCaptureSpecialist()),
    LocalTextSpecialistWorker(DecisionSupportSpecialist()),
    LocalTextSpecialistWorker(FileOrganizationSpecialist()),
    LocalTextSpecialistWorker(WellnessHabitsSpecialist()),
    LocalTextSpecialistWorker(LearningPlanSpecialist()),
    GitHubResearchWorker(),
)

MULTI_WORKER_SIGNALS = ("同时", "并且", "并生成", "并安排", "并整理", "多专员", "多 agent", "multi-agent")
EXTERNAL_ACTION_RULES = (
    ("付款", "irreversible", "payment"),
    ("支付", "irreversible", "payment"),
    ("转账", "irreversible", "payment"),
    ("删除", "irreversible", "delete"),
    ("发送邮件", "external", "email_send"),
    ("发邮件", "external", "email_send"),
    ("发封邮件", "external", "email_send"),
    ("发送消息", "external", "message_send"),
    ("发消息", "external", "message_send"),
    ("微信发给", "external", "message_send"),
    ("创建日历", "external", "calendar_create"),
    ("创建日程", "external", "calendar_create"),
    ("添加日历", "external", "calendar_create"),
    ("添加到日历", "external", "calendar_create"),
    ("新建日程", "external", "calendar_create"),
    ("移动文件", "external", "file_move"),
    ("重命名文件", "external", "file_rename"),
    ("归档文件", "external", "file_move"),
    ("提交表单", "external", "browser_form_submit"),
    ("登录网站", "external", "browser_login"),
    ("登录账号", "external", "browser_login"),
    ("预约", "external", "browser_appointment"),
    ("预订", "external", "browser_appointment"),
    ("购买", "irreversible", "browser_purchase"),
    ("下单", "irreversible", "browser_purchase"),
)

DRAFT_ONLY_SIGNALS = ("草稿", "方案", "预览", "建议", "模板")

UNAVAILABLE_EXTERNAL_ACTION_SIGNALS = (
    "订票",
    "叫车",
    "打车",
    "控制电脑",
)


def _matching_workers(spec: TaskSpec) -> list[object]:
    return [candidate for candidate in WORKERS if candidate.can_handle(spec)]


def _requires_coordination(spec: TaskSpec, workers: list[object]) -> bool:
    goal = spec.goal.casefold()
    return len(workers) > 1 and any(signal in goal for signal in MULTI_WORKER_SIGNALS)


def _external_action_details(goal: str) -> tuple[str, str] | None:
    normalized = goal.casefold()
    if any(signal in normalized for signal in DRAFT_ONLY_SIGNALS):
        return None
    for signal, permission_level, action_kind in EXTERNAL_ACTION_RULES:
        if signal in normalized:
            return permission_level, action_kind
    return None


def _run_coordinated_task(spec: TaskSpec, workers: list[object]) -> dict:
    """Run isolated specialist steps, preserve partial results, then synthesize under one parent."""
    worker_names = [getattr(worker, "name") for worker in workers]
    task_id = create_task("multi_specialist", spec.goal, spec.permission_level)
    plan = [
        "识别互不越权的子任务并分派给相应专员。",
        "分别执行子任务并保留每个子任务的日志。",
        "汇总结果、边界和待确认事项，不执行外部写操作。",
    ]
    record_task_event(task_id, "started", f"已创建多专员父任务，分派：{', '.join(worker_names)}")
    specialist_goals = {
        "meeting_minutes": "整理会议纪要",
        "group_summary": "总结群消息",
        "document_summary": "生成文档摘要",
        "task_planner": "制定执行计划",
        "schedule_draft": "生成日程草稿",
        "knowledge_capture": "提取个人知识候选",
        "decision_support": "进行决策比较",
        "file_organization": "生成文件整理预览",
        "wellness_habits": "制定健康习惯草稿",
        "learning_plan": "制定学习计划",
    }
    child_results: list[tuple[str, dict]] = []
    child_failures: list[tuple[str, str]] = []
    try:
        for index, step in enumerate(plan, 1):
            record_task_event(task_id, "plan", f"{index}. {step}")
        for index, worker in enumerate(workers, 1):
            worker_name = getattr(worker, "name")
            step_goal = specialist_goals.get(worker_name, spec.goal)
            create_coordination_step(task_id, index, worker_name, step_goal)
            record_task_event(task_id, "assignment", f"步骤 {index} → {worker_name}：{step_goal}")
        synthesis_index = len(workers) + 1
        dependencies = json.dumps(list(range(1, synthesis_index)), ensure_ascii=False)
        create_coordination_step(task_id, synthesis_index, "orchestrator_synthesis", "汇总专员结果与失败边界", dependencies)

        for index, worker in enumerate(workers, 1):
            worker_name = getattr(worker, "name")
            step_goal = specialist_goals.get(worker_name, spec.goal)
            update_coordination_step(task_id, index, "running")
            try:
                child_context = dict(spec.context)
                child_context["text"] = spec.context.get("text") or spec.goal
                child_spec = replace(
                    spec, goal=step_goal, context=child_context, assigned_workers=(worker_name,)
                )
                child_result = worker.execute(child_spec)
                child_results.append((worker_name, child_result))
                update_coordination_step(
                    task_id, index, "completed", int(child_result["task_id"]), str(child_result["response"])
                )
                record_task_event(task_id, "child_completed", f"步骤 {index}：{worker_name} → 子任务 #{child_result['task_id']}")
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                child_failures.append((worker_name, error))
                update_coordination_step(task_id, index, "failed", error=error)
                record_task_event(task_id, "child_failed", f"步骤 {index}：{worker_name} → {error}")

        if not child_results:
            update_coordination_step(task_id, synthesis_index, "blocked", error="所有专员步骤均失败，无法生成可靠汇总。")
            raise RuntimeError("所有专员步骤均失败，无法生成可靠汇总。")

        update_coordination_step(task_id, synthesis_index, "running")
        sections = []
        for worker_name, child_result in child_results:
            sections.append(f"## {worker_name}\n\n{child_result['response']}")
        overview = [f"- ✅ {name}：子任务已完成" for name, _ in child_results]
        overview.extend(f"- ❌ {name}：{error}" for name, error in child_failures)
        response = f"# 多专员任务汇总（父任务 #{task_id}）\n\n## 执行概览\n\n" + "\n".join(overview) + "\n\n---\n\n" + "\n\n---\n\n".join(sections)
        update_coordination_step(task_id, synthesis_index, "completed", result_summary=response)
        record_task_event(
            task_id,
            "verification",
            f"已汇总 {len(child_results)} 个成功结果，保留 {len(child_failures)} 个失败边界；未经过外部写适配器。",
        )
        record_task_event(task_id, "completed", "完成方式：coordinated_local_or_read_only")
        complete_task(task_id, response)
        publish_event("task", "completed", "info", f"多专员任务 #{task_id} 已完成", response[:500], f"task:completed:{task_id}")
        return {
            "task_id": task_id,
            "response": response,
            "trace": {
                "mode": "multi_specialist_partial" if child_failures else "multi_specialist",
                "tools_used": worker_names,
                "worker": "orchestrator",
            },
            "plan": plan,
            "child_task_ids": [child_result["task_id"] for _, child_result in child_results],
            "failed_workers": [name for name, _ in child_failures],
        }
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        record_task_event(task_id, "failed", error)
        fail_task(task_id, error)
        publish_event("task", "failed", "warning", f"多专员任务 #{task_id} 执行失败", error, f"task:failed:{task_id}")
        raise


def build_task_spec(goal: str, entrypoint: str, text: str = "", sender_id: str = "") -> TaskSpec:
    cleaned_goal = goal.strip()
    if not cleaned_goal:
        raise ValueError("Task goal cannot be empty")
    permission_level = "prepare" if any(word in cleaned_goal.lower() for word in ("关注", "follow")) else "read"
    return TaskSpec(
        goal=cleaned_goal,
        entrypoint=entrypoint,
        permission_level=permission_level,
        context={"entrypoint": entrypoint, "text": text.strip(), "sender_id": sender_id},
    )


def run_personal_task(goal: str, entrypoint: str = "web", text: str = "", sender_id: str = "") -> dict:
    """Route a natural-language goal to one specialist worker, truthfully rejecting unsupported work."""
    spec = build_task_spec(goal, entrypoint, text, sender_id)
    external_action = _external_action_details(spec.goal)
    if external_action is not None:
        permission_level, action_kind = external_action
        if action_kind in {"file_move", "file_rename"}:
            result = prepare_file_operation_task(spec.goal, action_kind)
        else:
            result = prepare_external_action_task(spec.goal, permission_level, action_kind)
        resolved_spec = replace(
            spec,
            permission_level=permission_level,
            plan=tuple(result.get("plan", [])),
            assigned_workers=("permission_audit",),
        )
        result["trace"]["worker"] = "permission_audit"
        result["spec"] = asdict(resolved_spec)
        record_task_event(result["task_id"], "orchestration", json.dumps(asdict(resolved_spec), ensure_ascii=False))
        return result
    workers = _matching_workers(spec)
    if not workers:
        if any(signal in spec.goal.casefold() for signal in UNAVAILABLE_EXTERNAL_ACTION_SIGNALS):
            return {
                "task_id": None,
                "response": "这个目标需要尚未接入或尚未授权的外部工具，我不能声称已经代办。当前可以先讨论方案或生成草稿。",
                "trace": {"mode": "unavailable", "tools_used": [], "worker": None},
                "plan": [],
                "spec": asdict(spec),
            }
        result = run_general_conversation_task(spec.goal, str(spec.context.get("sender_id") or ""))
        resolved_spec = replace(spec, plan=tuple(result.get("plan", [])), assigned_workers=("general_conversation",))
        result["trace"]["worker"] = "general_conversation"
        result["spec"] = asdict(resolved_spec)
        record_task_event(result["task_id"], "orchestration", json.dumps(asdict(resolved_spec), ensure_ascii=False))
        return result

    if _requires_coordination(spec, workers):
        result = _run_coordinated_task(spec, workers)
        assigned_workers = tuple(getattr(worker, "name") for worker in workers)
        resolved_spec = replace(spec, complexity="multi_worker", plan=tuple(result.get("plan", [])), assigned_workers=assigned_workers)
    else:
        worker = workers[0]
        result = worker.execute(spec)
        resolved_spec = replace(spec, plan=tuple(result.get("plan", [])), assigned_workers=(worker.name,))
        result["trace"]["worker"] = worker.name
    result["spec"] = asdict(resolved_spec)
    record_task_event(
        result["task_id"],
        "orchestration",
        json.dumps(asdict(resolved_spec), ensure_ascii=False),
    )
    return result
