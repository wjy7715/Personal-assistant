"""Small deterministic command surface for managing tasks from WeChat."""

from __future__ import annotations

import re
import hmac
import json
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from ..database import (
    pending_confirmation_requests,
    confirm_confirmation_request,
    queue_wechat_job_retry,
    recent_tasks,
    recent_wechat_jobs,
    record_task_event,
    request_wechat_job_cancel,
    task_by_id,
    task_events,
    wechat_job_by_code,
    reminder_task_belongs_to_sender,
    reminder_by_code,
    calendar_event_by_code,
    calendar_task_belongs_to_sender,
    coordination_steps,
    email_draft_by_code,
    email_draft_by_task,
    email_task_belongs_to_sender,
    personal_task_capture_belongs_to_sender,
    sender_storage_hash,
)
from ..tasks import authorize_external_action_task, cancel_external_action_task
from ..reminders import (
    REMINDER_ACTION,
    REMINDER_UPDATE_ACTION,
    cancel_wechat_reminder,
    is_reminder_creation_request,
    prepare_wechat_reminder,
    prepare_wechat_reminder_update,
    reminder_list,
    reminder_status,
    retry_wechat_reminder,
)
from ..wechat_files import create_upload_link, upload_session_status
from ..knowledge_service import (
    KNOWLEDGE_DELETE_ACTION,
    KNOWLEDGE_UPLOAD_ACTION,
    authorize_knowledge_delete,
    authorize_knowledge_upload,
    knowledge_list,
    prepare_knowledge_delete,
    prepare_knowledge_upload,
    search_knowledge,
)
from ..memory_service import (
    MEMORY_CREATE_ACTION,
    MEMORY_DELETE_ACTION,
    MEMORY_UPDATE_ACTION,
    authorize_memory_action,
    memory_list,
    memory_search,
    prepare_memory_create,
    prepare_memory_delete,
    prepare_memory_update,
)
from ..life_monitoring import (
    LIFE_MONITOR_CREATE_ACTION,
    authorize_life_monitor,
    cancel_monitor,
    due_query,
    life_monitor_list,
    life_monitor_status,
    prepare_life_monitor,
    public_signal_query,
    weather_query,
)
from ..crm_service import (
    CONTACT_CREATE_ACTION,
    CONTACT_DELETE_ACTION,
    CONTACT_UPDATE_ACTION,
    authorize_contact_action,
    contact_detail,
    contact_list,
    follow_up_draft,
    prepare_contact_delete,
    prepare_contact_from_email,
    prepare_contact_from_text,
    prepare_contact_update,
    prepare_contacts_from_meeting,
)
from ..calendar_service import (
    CALENDAR_CANCEL_ACTION,
    CALENDAR_CREATE_ACTION,
    calendar_agenda,
    calendar_conflicts,
    calendar_list,
    calendar_status,
    is_calendar_creation_request,
    prepare_calendar_cancel,
    prepare_calendar_event,
    prepare_calendar_update,
    suggest_free_slots,
)
from ..email_service import (
    EMAIL_SEND_ACTION,
    cancel_email,
    email_list,
    email_status,
    is_email_send_request,
    prepare_email_send,
)
from ..email_inbox_service import prepare_inbox_calendar, prepare_inbox_reply
from ..task_center import (
    PERSONAL_TASKS_CREATE_ACTION,
    change_task_status,
    is_task_capture_request,
    prepare_task_calendar,
    prepare_task_capture,
    prepare_task_email,
    prepare_task_reminder,
    task_center_daily_brief,
    task_center_detail,
    task_center_list,
)
from .text import MAX_WECHAT_TEXT_BYTES


STATUS_LABELS = {
    "running": "执行中",
    "completed": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
    "awaiting_confirmation": "等待确认",
    "authorized_pending_adapter": "已授权，等待工具",
}

TASK_TYPE_LABELS = {
    "general_conversation": "通用对话",
    "web_research": "网页搜索",
    "daily_github_recommendation": "GitHub 每日推荐",
    "github_research": "GitHub 查询",
    "repository_comparison": "项目对比",
    "multi_specialist": "多专员任务",
    "external_action_draft": "外部操作草稿",
    "document_import_summary": "文档摘要",
    "wechat_reminder": "微信定时提醒",
    "calendar_event": "日历事件",
    "email_message": "邮件发送",
    "personal_task_capture": "个人任务录入",
    "email_inbox_summary": "邮箱收件摘要",
    "knowledge_upload_authorization": "知识文件授权",
    "knowledge_import": "本地知识源",
    "knowledge_delete": "删除知识源",
    "memory_create": "保存长期记忆",
    "memory_update": "修改长期记忆",
    "memory_delete": "删除长期记忆",
    "life_monitor_create": "生活监控",
    "contact_create": "保存联系人",
    "contact_update": "修改联系人",
    "contact_delete": "删除联系人",
}


@dataclass(frozen=True)
class CommandResult:
    handled: bool
    reply: str = ""
    task_id: int | None = None
    active_delivery: bool = False
    deferred_request: str = ""
    job_code: str = ""


def _task_label(task: dict) -> str:
    return TASK_TYPE_LABELS.get(str(task["task_type"]), str(task["task_type"]))


def _status_label(task: dict) -> str:
    return STATUS_LABELS.get(str(task["status"]), str(task["status"]))


def _created_label(value: str) -> str:
    try:
        local = datetime.fromisoformat(value).astimezone(ZoneInfo("Asia/Shanghai"))
        return local.strftime("%m-%d %H:%M")
    except (TypeError, ValueError):
        return "时间未知"


def _help() -> str:
    return (
        "可用命令：\n"
        "• 最近任务：查看最近 5 个任务\n"
        "• 进度：查看最新微信任务\n"
        "• 进度 W0001：查看短编号任务\n"
        "• 结果 11：重新发送已完成任务的结果\n"
        "• 推送状态 11：查看结果是否已通过微信投递\n"
        "• 取消任务 W0001：取消排队任务或请求停止运行任务\n"
        "• 重试 W0001：重试失败任务或重新投递已完成任务\n\n"
        "• 协作进度 38：查看多专员父任务的分步状态\n\n"
        "任务中心：\n"
        "• 把刚才会议纪要里的行动项加入任务中心\n"
        "• 把刚才文件里的待办加入任务中心 / 把刚才聊天结果加入任务中心\n"
        "• 添加任务（可填写事项、负责人、截止、优先级）\n"
        "• 今天要做什么 / 哪些任务逾期了 / 查看任务中心\n"
        "• 今日复盘 / 任务晚报\n"
        "• 任务详情 T0001 / 完成任务 T0001 / 重新打开任务 T0001\n\n"
        "• 为任务 T0001 创建提醒 / 创建日程\n"
        "• 为任务 T0001 写邮件（换行填写收件人、主题、正文）\n\n"
        "• 确认 CONFIRM-XXXXXXXX（或单独发送完整确认码）：明确授权已展示的外部操作草稿\n\n"
        "• 上传知识文件：确认后建立一次性本地知识文件上传\n"
        "• 查看知识库 / 知识库查询 关键词 / 删除知识 K0001\n\n"
        "长期记忆：\n"
        "• 记住偏好：方案讨论保持简洁（事实/偏好/决定/任务均需确认）\n"
        "• 查看长期记忆 / 记忆查询 Agent 开发\n"
        "• 修改记忆 M0001：新内容 / 删除记忆 M0001\n\n"
        "生活监控：\n"
        "• 天气 北京 / 到期事项\n"
        "• 查询价格 https://公开页面 / 查询库存、快递、通勤 + HTTPS 页面\n"
        "• 监控天气 北京 每2小时 / 监控价格 https://公开页面\n"
        "• 查看生活监控 / 监控状态 L0001 / 取消监控 L0001\n\n"
        "联系人：\n"
        "• 保存联系人（换行填写姓名、关系、邮箱、备注、跟进）\n"
        "• 从邮件 I0001 提取联系人 / 从会议提取联系人 + 会议文本\n"
        "• 查看联系人 / 联系人详情 P0001 / 修改联系人 P0001 / 删除联系人 P0001\n"
        "• 生成跟进草稿 P0001（只生成，不发送）\n\n"
        "提醒命令：\n"
        "• 明天下午3点提醒我提交周报：生成待确认提醒草稿\n"
        "• 查看提醒：查看最近提醒\n"
        "• 提醒状态 R0001：查看提醒详情\n"
        "• 取消提醒 R0001：取消尚未发送的提醒\n"
        "• 修改提醒 R0001 为 明天下午4点提交周报：确认后覆盖原提醒\n"
        "• 重试提醒 R0001：重试失败推送\n\n"
        "文件命令：\n"
        "• 上传文件：获取 10 分钟有效的一次性 HTTPS 上传页\n"
        "• 文件状态 F0001：查看文件总结进度\n\n"
        "整理命令：\n"
        "• 整理会议纪要：换行粘贴会议记录\n"
        "• 总结群消息：换行粘贴群聊片段\n\n"
        "日历命令：\n"
        "• 创建日程 明天下午3点项目会，持续1小时\n"
        "• 查看日程\n"
        "• 今日日程 / 本周日程 / 检查日程冲突 / 明天有哪些空闲时间\n"
        "• 日程状态 C0001\n\n"
        "• 修改日程 C0001 为 明天下午4点新会议，持续1小时\n"
        "• 取消日程 C0001（需要确认）\n\n"
        "邮件命令：\n"
        "• 查看未读邮件 / 查看重要邮件：通过 QQ IMAP 只读生成摘要\n"
        "• 回复邮件 I0001（换行填写正文）：生成待确认回复\n"
        "• 把邮件 I0001 加入任务中心 / 转为日程\n"
        "• 发送邮件（换行填写收件人、主题、正文）\n"
        "• 查看邮件\n"
        "• 邮件状态 E0001\n"
        "• 取消邮件 E0001\n\n"
        "也可以说“看看最近的任务”“我的任务进度”“取消任务 W0001”。"
    )


def _task_status(task_id: int | None) -> CommandResult:
    task = task_by_id(task_id) if task_id is not None else next(iter(recent_tasks(1)), None)
    if task is None:
        return CommandResult(True, "没有找到对应任务。")
    task_id = int(task["id"])
    reply = f"任务 #{task_id}\n类型：{_task_label(task)}\n状态：{_status_label(task)}\n创建：{_created_label(task['created_at'])}"
    if task["status"] == "failed":
        reply += "\n说明：任务失败，详情已保留在网页任务历史中。"
    elif task["status"] == "awaiting_confirmation":
        reply += f"\n可发送“取消 {task_id}”撤销；确认操作仍需在网页核对计划和确认码。"
    elif task["status"] == "completed":
        reply += "\n结果已保存到任务历史。"
    return CommandResult(True, reply, task_id)


def _recent() -> CommandResult:
    tasks = recent_tasks(5)
    if not tasks:
        return CommandResult(True, "目前还没有任务。")
    lines = ["最近任务："]
    for task in tasks:
        lines.append(
            f"#{task['id']}｜{_task_label(task)}｜{_status_label(task)}｜{_created_label(task['created_at'])}"
        )
    lines.append("\n发送“进度 任务编号”查看详情。")
    return CommandResult(True, "\n".join(lines))


def _job_status(job_code: str | None, sender_id: str) -> CommandResult:
    job = wechat_job_by_code(job_code, sender_id) if job_code else next(iter(recent_wechat_jobs(sender_id, 1)), None)
    if job is None:
        return CommandResult(True, "没有找到对应的微信任务。")
    status_labels = {
        "queued": "已收到，等待处理",
        "running": "处理中",
        "cancellation_requested": "已请求取消",
        "completed": "已完成",
        "failed": "失败，可重试",
        "cancelled": "已取消",
    }
    reply = (
        f"任务 {job['short_code']}\n状态：{status_labels.get(str(job['status']), job['status'])}"
        f"\n尝试次数：{job['attempts']}\n创建：{_created_label(job['created_at'])}"
    )
    if job.get("task_id"):
        reply += f"\n内部任务：#{job['task_id']}"
    if job["status"] == "failed":
        reply += f"\n可发送“重试 {job['short_code']}”。失败详情已保留在任务记录中。"
    if job["delivery_status"] == "failed":
        reply += f"\n结果推送失败，可发送“重试 {job['short_code']}”重新投递。"
    return CommandResult(True, reply, int(job["task_id"]) if job.get("task_id") else None, job_code=str(job["short_code"]))


def _recent_jobs(sender_id: str) -> CommandResult:
    jobs = recent_wechat_jobs(sender_id, 5)
    if not jobs:
        return _recent()
    labels = {
        "queued": "等待处理",
        "running": "处理中",
        "cancellation_requested": "请求取消",
        "completed": "已完成",
        "failed": "失败",
        "cancelled": "已取消",
    }
    lines = ["最近微信任务："]
    for job in jobs:
        lines.append(f"{job['short_code']}｜{labels.get(job['status'], job['status'])}｜{_created_label(job['created_at'])}")
    lines.append("\n发送“进度 W0001”查看详情。")
    return CommandResult(True, "\n".join(lines))


def _cancel_job(job_code: str, sender_id: str) -> CommandResult:
    outcome = request_wechat_job_cancel(job_code, sender_id)
    if outcome == "not_found":
        return CommandResult(True, f"没有找到任务 {job_code.upper()}。")
    if outcome == "cancelled":
        return CommandResult(True, f"任务 {job_code.upper()} 已在执行前取消。", job_code=job_code.upper())
    if outcome == "cancellation_requested":
        return CommandResult(
            True,
            f"任务 {job_code.upper()} 已记录取消请求。当前步骤可能已开始，系统会停止后续结果推送；我不会伪装成进程已被强制终止。",
            job_code=job_code.upper(),
        )
    return CommandResult(True, f"任务 {job_code.upper()} 当前状态为“{outcome}”，无法取消。", job_code=job_code.upper())


def _retry_job(job_code: str, sender_id: str) -> CommandResult:
    existing = wechat_job_by_code(job_code, sender_id)
    if existing and existing["status"] == "completed" and existing.get("task_id"):
        task = task_by_id(int(existing["task_id"]))
        result = str(task.get("result") or "").strip() if task else ""
        if result:
            return CommandResult(
                True,
                f"任务 {existing['short_code']} 的完成结果：\n\n{result}",
                int(existing["task_id"]),
                active_delivery=True,
                job_code=str(existing["short_code"]),
            )
    job = queue_wechat_job_retry(job_code, sender_id)
    if job is None:
        return CommandResult(True, f"任务 {job_code.upper()} 不存在，或当前状态不允许重试。")
    return CommandResult(
        True,
        f"已收到重试请求，任务编号仍为 {job['short_code']}。",
        int(job["task_id"]) if job.get("task_id") else None,
        deferred_request=str(job["request_text"]),
        job_code=str(job["short_code"]),
    )


def _confirm_action(confirmation_code: str, sender_id: str = "") -> CommandResult:
    pending = pending_confirmation_requests()
    request = next(
        (item for item in pending if hmac.compare_digest(str(item["confirmation_code"]), confirmation_code)),
        None,
    )
    if request is None:
        return CommandResult(True, "确认码不存在、已过期或已使用；没有执行任何外部操作。")
    if request["action_kind"] == REMINDER_ACTION:
        if not sender_id or not reminder_task_belongs_to_sender(int(request["task_id"]), sender_id):
            return CommandResult(True, "这个提醒确认码不属于当前绑定用户；没有创建提醒。")
    elif request["action_kind"] == REMINDER_UPDATE_ACTION:
        plan = json.loads(str(request["plan_json"]))
        if not sender_id or not reminder_by_code(str(plan.get("reminder_code") or ""), sender_id):
            return CommandResult(True, "这个提醒修改确认码不属于当前绑定用户；没有修改提醒。")
    elif request["action_kind"] == CALENDAR_CREATE_ACTION:
        if not sender_id or not calendar_task_belongs_to_sender(int(request["task_id"]), sender_id):
            return CommandResult(True, "这个日程确认码不属于当前绑定用户；没有创建日历文件。")
    elif request["action_kind"] == CALENDAR_CANCEL_ACTION:
        plan = json.loads(str(request["plan_json"]))
        if not sender_id or not calendar_event_by_code(str(plan.get("calendar_code") or ""), sender_id):
            return CommandResult(True, "这个日程取消确认码不属于当前绑定用户；没有取消日程。")
    elif request["action_kind"] == EMAIL_SEND_ACTION:
        email_draft = email_draft_by_task(int(request["task_id"]))
        if email_draft and (not sender_id or not email_task_belongs_to_sender(int(request["task_id"]), sender_id)):
            return CommandResult(True, "这个邮件确认码不属于当前绑定用户；没有发送邮件。")
    elif request["action_kind"] == PERSONAL_TASKS_CREATE_ACTION:
        if not sender_id or not personal_task_capture_belongs_to_sender(int(request["task_id"]), sender_id):
            return CommandResult(True, "这个任务中心确认码不属于当前绑定用户；没有写入个人任务。")
    elif request["action_kind"] in {
        KNOWLEDGE_UPLOAD_ACTION, KNOWLEDGE_DELETE_ACTION,
        MEMORY_CREATE_ACTION, MEMORY_UPDATE_ACTION, MEMORY_DELETE_ACTION,
        LIFE_MONITOR_CREATE_ACTION,
        CONTACT_CREATE_ACTION, CONTACT_UPDATE_ACTION, CONTACT_DELETE_ACTION,
    }:
        plan = json.loads(str(request["plan_json"]))
        if not sender_id or not hmac.compare_digest(str(plan.get("sender_hash") or ""), sender_storage_hash(sender_id)):
            return CommandResult(True, "这个确认码不属于当前绑定用户；没有保存、修改或删除任何个人内容。")
    try:
        confirmed = confirm_confirmation_request(int(request["id"]), confirmation_code)
        action_kind = str(confirmed["action_kind"])
        if action_kind == KNOWLEDGE_UPLOAD_ACTION:
            response = authorize_knowledge_upload(int(confirmed["task_id"]), sender_id)
        elif action_kind == KNOWLEDGE_DELETE_ACTION:
            plan = json.loads(str(confirmed["plan_json"]))
            response = authorize_knowledge_delete(
                int(confirmed["task_id"]), str(plan.get("source_code") or ""), sender_id
            )
        elif action_kind in {MEMORY_CREATE_ACTION, MEMORY_UPDATE_ACTION, MEMORY_DELETE_ACTION}:
            plan = json.loads(str(confirmed["plan_json"]))
            response = authorize_memory_action(int(confirmed["task_id"]), action_kind, plan, sender_id)
        elif action_kind == LIFE_MONITOR_CREATE_ACTION:
            response = authorize_life_monitor(int(confirmed["task_id"]), sender_id)
        elif action_kind in {CONTACT_CREATE_ACTION, CONTACT_UPDATE_ACTION, CONTACT_DELETE_ACTION}:
            plan = json.loads(str(confirmed["plan_json"]))
            response = authorize_contact_action(int(confirmed["task_id"]), action_kind, plan, sender_id)
        else:
            response = authorize_external_action_task(int(confirmed["task_id"]), action_kind)
        return CommandResult(True, f"任务 #{confirmed['task_id']} 已记录明确授权。\n{response}", int(confirmed["task_id"]))
    except (PermissionError, ValueError) as exc:
        return CommandResult(True, f"确认失败：{exc}。没有执行任何外部操作。")


def _cancel(task_id: int) -> CommandResult:
    task = task_by_id(task_id)
    if task is None:
        return CommandResult(True, f"没有找到任务 #{task_id}。")
    status = str(task["status"])
    if status == "awaiting_confirmation":
        pending = pending_confirmation_requests(task_id)
        if not pending:
            return CommandResult(True, f"任务 #{task_id} 已没有可取消的确认请求。", task_id)
        response = cancel_external_action_task(task_id, int(pending[0]["id"]))
        return CommandResult(True, f"任务 #{task_id} 已取消。\n{response}", task_id)
    if status == "running":
        record_task_event(task_id, "cancel_rejected", "微信请求取消，但当前执行器不支持安全强制中断。")
        return CommandResult(
            True,
            f"任务 #{task_id} 已开始执行，当前专员还不支持安全强制中断；我没有伪装成已取消。结果仍会写入任务历史。",
            task_id,
        )
    return CommandResult(True, f"任务 #{task_id} 当前状态为“{_status_label(task)}”，无法取消。", task_id)


def _result(task_id: int) -> CommandResult:
    task = task_by_id(task_id)
    if task is None:
        return CommandResult(True, f"没有找到任务 #{task_id}。")
    status = str(task["status"])
    if status != "completed":
        return CommandResult(True, f"任务 #{task_id} 当前状态为“{_status_label(task)}”，还没有可发送的完成结果。", task_id)
    result = str(task.get("result") or "").strip()
    if not result:
        return CommandResult(True, f"任务 #{task_id} 已完成，但没有保存可发送的文本结果。", task_id)
    return CommandResult(True, f"任务 #{task_id} 的完成结果：\n\n{result}", task_id, active_delivery=True)


def _delivery_status(task_id: int | None) -> CommandResult:
    task = task_by_id(task_id) if task_id is not None else next(iter(recent_tasks(1)), None)
    if task is None:
        return CommandResult(True, "没有找到对应任务。")
    task_id = int(task["id"])
    deliveries = [event for event in task_events(task_id) if event["event_type"] == "wechat_delivery"]
    if not deliveries:
        return CommandResult(True, f"任务 #{task_id} 暂无主动推送记录；它可能仍在执行，或结果是通过被动回复返回的。", task_id)
    details = str(deliveries[-1]["details"])
    if "delivered" in details or "user_confirmed" in details:
        label = "微信接口已接受投递"
    elif "failed" in details:
        label = "投递失败，可发送“结果 {0}”手动补发".format(task_id)
    else:
        label = details
    return CommandResult(True, f"任务 #{task_id}\n最新推送状态：{label}", task_id)


def _coordination_status(task_id: int) -> CommandResult:
    steps = coordination_steps(task_id)
    if not steps:
        return CommandResult(True, f"任务 #{task_id} 没有多专员执行图。", task_id)
    labels = {"pending": "等待", "running": "执行中", "completed": "已完成", "failed": "失败", "blocked": "依赖阻塞"}
    lines = [f"多专员父任务 #{task_id}："]
    for step in steps:
        child = f"｜子任务 #{step['child_task_id']}" if step["child_task_id"] else ""
        lines.append(
            f"{step['step_index']}. {step['worker_name']}｜{labels.get(step['status'], step['status'])}{child}"
        )
        if step["error"]:
            lines.append(f"   说明：{step['error']}")
    return CommandResult(True, "\n".join(lines), task_id)


def parse_task_command(text: str, sender_id: str = "") -> CommandResult:
    normalized = text.strip()
    lowered = normalized.casefold()
    nonempty_lines = [line.strip() for line in normalized.splitlines() if line.strip()]
    command_line_pattern = re.compile(
        r"^(?:查看任务中心|任务详情\s*[Tt][0-9A-Za-z]{4,8}|完成任务\s*[Tt][0-9A-Za-z]{4,8}|"
        r"重新打开任务\s*[Tt][0-9A-Za-z]{4,8}|(?:为|把)任务\s*[Tt][0-9A-Za-z]{4,8}|"
        r"查看提醒|提醒状态\s*[Rr][0-9A-Za-z]{4,8}|取消提醒\s*[Rr][0-9A-Za-z]{4,8}|"
        r"查看生活监控|监控状态\s+|生活监控状态\s+|取消监控\s+|停止监控\s+|"
        r"查看联系人|联系人列表|联系人详情\s+|生成跟进草稿\s+|联系人跟进草稿\s+|"
        r"把刚才(?:文件|文档|聊天|对话|结果).*任务中心)"
    )
    if sum(bool(command_line_pattern.match(line)) for line in nonempty_lines) > 1:
        return CommandResult(
            True,
            "检测到你在一条消息中放了多条操作命令。为避免把上一条命令误当成提醒或邮件正文，请每次只发送一条命令；本次没有创建或修改任何内容。",
        )
    if lowered in {"帮助", "菜单", "help", "/help"}:
        return CommandResult(True, _help())
    confirmation_match = re.fullmatch(r"(?:明确)?确认\s+(CONFIRM-[A-Fa-f0-9]{8})", normalized)
    bare_confirmation_match = re.fullmatch(
        r"`?(CONFIRM-[A-Fa-f0-9]{8})`?[，。、；;]?",
        normalized,
    )
    matched_confirmation = confirmation_match or bare_confirmation_match
    if matched_confirmation:
        return _confirm_action(matched_confirmation.group(1).upper(), sender_id)
    if re.match(r"^(?:(?:明确)?确认(?:\s|$)|`?CONFIRM-)", normalized, re.IGNORECASE):
        return CommandResult(
            True,
            "确认失败：确认码格式不完整或含有额外内容。请发送“确认 CONFIRM-XXXXXXXX”，或单独发送完整的 8 位确认码；本次没有授权或执行任何操作。",
        )
    if sender_id and re.fullmatch(r"(?:监控状态|生活监控状态|取消监控|停止监控)\s+L(?:实际编号|[Xx]{4})", normalized):
        return CommandResult(
            True,
            "L实际编号/Lxxxx 是占位符。请从下面列表复制真实编号，例如：监控状态 L0001。\n\n"
            + life_monitor_list(sender_id),
        )
    if sender_id and re.fullmatch(r"(?:联系人详情|删除联系人|生成跟进草稿|联系人跟进草稿)\s+P(?:实际编号|[Xx]{4})", normalized):
        return CommandResult(
            True,
            "P实际编号/Pxxxx 是占位符。请从下面列表复制真实编号，例如：联系人详情 P0001。\n\n"
            + contact_list(sender_id),
        )
    if lowered in {"最近任务", "任务列表", "最近", "最近的任务", "查看最近任务", "看看最近的任务", "我的最近任务"}:
        return _recent_jobs(sender_id) if sender_id else _recent()
    job_status_match = re.fullmatch(
        r"(?:(?:查看|查询|看看)?(?:我的)?任务)?(?:进度|状态)(?:是?什么|到哪(?:里|儿)?了)?(?:\s*([Ww][0-9A-Za-z]{4,8}))?",
        normalized,
    )
    if job_status_match and sender_id:
        return _job_status(job_status_match.group(1), sender_id)
    explicit_job_status = re.fullmatch(r"(?:任务)?\s*([Ww][0-9A-Za-z]{4,8})\s*(?:的)?(?:进度|状态)", normalized)
    if explicit_job_status and sender_id:
        return _job_status(explicit_job_status.group(1), sender_id)
    status_match = re.fullmatch(r"(?:进度|任务状态)(?:\s*#?(\d+))?", normalized)
    if status_match:
        value = status_match.group(1)
        return _task_status(int(value) if value else None)
    cancel_match = re.fullmatch(r"(?:取消任务|取消)\s*#?(\d+)", normalized)
    if cancel_match:
        return _cancel(int(cancel_match.group(1)))
    cancel_job_match = re.fullmatch(r"(?:请)?(?:帮我)?取消(?:任务)?\s*([Ww][0-9A-Za-z]{4,8})", normalized)
    if cancel_job_match and sender_id:
        return _cancel_job(cancel_job_match.group(1), sender_id)
    retry_job_match = re.fullmatch(r"(?:请)?(?:帮我)?(?:重试|重新执行|重新发送)(?:任务)?\s*([Ww][0-9A-Za-z]{4,8})", normalized)
    if retry_job_match and sender_id:
        return _retry_job(retry_job_match.group(1), sender_id)
    result_match = re.fullmatch(r"(?:结果|查看结果|重发结果)\s*#?(\d+)", normalized)
    if result_match:
        return _result(int(result_match.group(1)))
    delivery_match = re.fullmatch(r"(?:推送状态|投递状态)(?:\s*#?(\d+))?", normalized)
    if delivery_match:
        value = delivery_match.group(1)
        return _delivery_status(int(value) if value else None)
    coordination_match = re.fullmatch(r"(?:协作|多专员)(?:进度|状态)\s*(?:父任务)?\s*#?(\d+)", normalized)
    if coordination_match:
        return _coordination_status(int(coordination_match.group(1)))
    coordination_missing_id = re.fullmatch(
        r"(?:协作|多专员)(?:进度|状态)(?:\s*(?:父任务编号|任务编号))?", normalized
    )
    if coordination_missing_id:
        return CommandResult(True, "请把父任务编号替换为实际数字，例如：协作进度 40。不会创建新的 Agent 任务。")
    if sender_id and lowered in {"今天要做什么", "今天的任务", "今日任务", "查看今日任务"}:
        return CommandResult(True, task_center_list(sender_id, "today"))
    if sender_id and lowered in {"哪些任务逾期了", "逾期任务", "查看逾期任务"}:
        return CommandResult(True, task_center_list(sender_id, "overdue"))
    if sender_id and lowered in {"任务中心", "查看任务中心", "我的任务中心", "进行中的任务"}:
        return CommandResult(True, task_center_list(sender_id, "active"))
    if sender_id and lowered in {"今日复盘", "任务晚报", "今日任务复盘", "明日计划"}:
        return CommandResult(True, task_center_daily_brief(sender_id))
    personal_detail = re.fullmatch(r"(?:个人)?任务(?:详情|状态)\s*([Tt][0-9A-Za-z]{4,8})", normalized)
    if sender_id and personal_detail:
        return CommandResult(True, task_center_detail(personal_detail.group(1), sender_id))
    personal_complete = re.fullmatch(r"(?:标记)?完成任务\s*([Tt][0-9A-Za-z]{4,8})", normalized)
    if sender_id and personal_complete:
        return CommandResult(True, change_task_status(personal_complete.group(1), sender_id, "completed"))
    personal_cancel = re.fullmatch(r"取消(?:个人)?任务\s*([Tt][0-9A-Za-z]{4,8})", normalized)
    if sender_id and personal_cancel:
        return CommandResult(True, change_task_status(personal_cancel.group(1), sender_id, "cancelled"))
    personal_reopen = re.fullmatch(r"重新打开任务\s*([Tt][0-9A-Za-z]{4,8})", normalized)
    if sender_id and personal_reopen:
        return CommandResult(True, change_task_status(personal_reopen.group(1), sender_id, "active"))
    task_reminder_match = re.fullmatch(
        r"(?:为|把)任务\s*([Tt][0-9A-Za-z]{4,8})\s*(?:创建|设置|转为|转换为)?\s*提醒\s*(.*)", normalized
    )
    if sender_id and task_reminder_match:
        try:
            prepared = prepare_task_reminder(task_reminder_match.group(1), sender_id, task_reminder_match.group(2))
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"任务提醒草稿未创建：{exc}")
    task_calendar_match = re.fullmatch(
        r"(?:为|把)任务\s*([Tt][0-9A-Za-z]{4,8})\s*(?:创建|设置|转为|转换为)?\s*(?:日程|日历)", normalized
    )
    if sender_id and task_calendar_match:
        try:
            prepared = prepare_task_calendar(task_calendar_match.group(1), sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"任务日程草稿未创建：{exc}")
    task_email_match = re.fullmatch(
        r"(?:为|把)任务\s*([Tt][0-9A-Za-z]{4,8})\s*(?:写|生成|创建)(?:一封)?邮件(?:草稿)?\s*([\s\S]*)",
        normalized,
    )
    if sender_id and task_email_match:
        try:
            prepared = prepare_task_email(task_email_match.group(1), task_email_match.group(2), sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(
                True,
                f"任务邮件草稿未创建：{exc}\n请使用：\n为任务 T0001 写邮件\n收件人：name@example.com\n主题：主题\n正文：正文",
            )
    if sender_id and is_task_capture_request(normalized):
        try:
            prepared = prepare_task_capture(normalized, sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(
                True,
                f"个人任务草稿未创建：{exc}\n可使用：\n添加任务\n事项：提交报告\n负责人：我\n截止：明天下午3点\n优先级：高",
            )
    if sender_id and lowered in {"查看提醒", "提醒列表", "我的提醒", "查看我的提醒", "最近提醒"}:
        return CommandResult(True, reminder_list(sender_id))
    if sender_id and lowered in {"上传文件", "总结文件", "文件总结", "上传文档", "总结文档"}:
        try:
            created = create_upload_link(sender_id)
            session = created["session"]
            return CommandResult(
                True,
                f"文件任务 {session['short_code']}\n请在 10 分钟内打开一次性上传页：\n{created['url']}\n\n"
                "支持 TXT、MD、CSV、LOG、PDF、DOCX、PNG、JPG、BMP、TIFF、WEBP，最大 5 MB。图片和扫描 PDF 使用本机 OCR；文件只在内存中处理，不保存原文件，链接使用一次后立即失效。",
            )
        except RuntimeError as exc:
            return CommandResult(True, f"暂时无法创建文件上传页：{exc}")
    if sender_id and lowered in {"上传知识文件", "添加知识文件", "建立知识库", "导入知识文件"}:
        prepared = prepare_knowledge_upload(sender_id)
        return CommandResult(True, prepared["response"], int(prepared["task_id"]))
    if sender_id and lowered in {"查看知识库", "知识库列表", "我的知识库", "查看知识源"}:
        return CommandResult(True, knowledge_list(sender_id))
    knowledge_query_match = re.fullmatch(r"(?:知识库查询|查询知识库|搜索知识库|问知识库)\s+(.+)", normalized)
    if sender_id and knowledge_query_match:
        reply = search_knowledge(knowledge_query_match.group(1), sender_id)
        return CommandResult(True, reply, active_delivery=len(reply.encode("utf-8")) > MAX_WECHAT_TEXT_BYTES)
    if sender_id and re.fullmatch(r"(?:删除知识|删除知识源)\s*[Kk][Xx]{4}", normalized):
        return CommandResult(
            True,
            "Kxxxx 是占位符，不是真实知识源编号。请从“查看知识库”返回的列表中复制实际编号，例如：删除知识 K0001。\n\n"
            + knowledge_list(sender_id),
        )
    knowledge_delete_match = re.fullmatch(r"(?:删除知识|删除知识源)\s*([Kk][0-9A-Za-z]{4,8})", normalized)
    if sender_id and knowledge_delete_match:
        try:
            prepared = prepare_knowledge_delete(knowledge_delete_match.group(1), sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"知识源删除草稿未创建：{exc}")
    memory_create_match = re.fullmatch(r"记住(事实|偏好|决定|任务)\s*[：:]\s*(.+)", normalized, re.DOTALL)
    if sender_id and memory_create_match:
        category = {"事实": "fact", "偏好": "preference", "决定": "decision", "任务": "task"}[memory_create_match.group(1)]
        try:
            prepared = prepare_memory_create(category, memory_create_match.group(2), sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"长期记忆草稿未创建：{exc}")
    if sender_id and lowered in {"查看长期记忆", "长期记忆", "我的记忆", "记忆列表"}:
        return CommandResult(True, memory_list(sender_id))
    memory_query_match = re.fullmatch(r"(?:记忆查询|查询记忆|搜索记忆)\s+(.+)", normalized, re.DOTALL)
    if sender_id and memory_query_match:
        return CommandResult(True, memory_search(memory_query_match.group(1), sender_id))
    memory_update_match = re.fullmatch(r"(?:修改|更新)记忆\s*([Mm][0-9A-Za-z]{4,8})\s*[：:]\s*(.+)", normalized, re.DOTALL)
    if sender_id and memory_update_match:
        try:
            prepared = prepare_memory_update(memory_update_match.group(1), memory_update_match.group(2), sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"记忆修改草稿未创建：{exc}")
    memory_delete_match = re.fullmatch(r"删除记忆\s*([Mm][0-9A-Za-z]{4,8})", normalized)
    if sender_id and memory_delete_match:
        try:
            prepared = prepare_memory_delete(memory_delete_match.group(1), sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"记忆删除草稿未创建：{exc}")
    weather_match = re.fullmatch(r"(?:查询|查看)?天气\s+(.+)", normalized)
    if sender_id and weather_match:
        try:
            return CommandResult(True, weather_query(weather_match.group(1)))
        except Exception as exc:
            return CommandResult(True, f"天气查询失败：{exc}。没有伪造结果。")
    if sender_id and lowered in {"到期事项", "查看到期事项", "账单到期", "查看账单和到期事项"}:
        return CommandResult(True, due_query(sender_id))
    signal_query_match = re.fullmatch(r"(?:查询|查看)(快递|通勤|价格|库存)\s+(https://\S+)(?:\s+(.+))?", normalized)
    if sender_id and signal_query_match:
        kind = {"快递": "courier", "通勤": "commute", "价格": "price", "库存": "inventory"}[signal_query_match.group(1)]
        try:
            return CommandResult(True, public_signal_query(kind, signal_query_match.group(2), signal_query_match.group(3) or ""))
        except Exception as exc:
            return CommandResult(True, f"{signal_query_match.group(1)}查询失败：{exc}。没有登录或执行外部操作。")
    life_monitor_match = re.fullmatch(r"监控(天气|快递|通勤|价格|库存|到期事项)\s*(.*)", normalized, re.DOTALL)
    if sender_id and life_monitor_match:
        label = life_monitor_match.group(1)
        target = life_monitor_match.group(2).strip()
        interval = 180 if label == "天气" else 1440 if label == "到期事项" else 360
        frequency = re.search(r"每\s*(\d+)\s*(分钟|小时|天)", target)
        if frequency:
            multiplier = {"分钟": 1, "小时": 60, "天": 1440}[frequency.group(2)]
            interval = int(frequency.group(1)) * multiplier
            target = (target[:frequency.start()] + target[frequency.end():]).strip()
        kind = {"天气": "weather", "快递": "courier", "通勤": "commute", "价格": "price", "库存": "inventory", "到期事项": "due"}[label]
        if kind == "weather":
            config = {"location": target}
        elif kind == "due":
            config = {}
        else:
            url = re.search(r"https://\S+", target)
            if not url:
                return CommandResult(True, f"{label}监控需要一个公开 HTTPS 状态页；不会要求账号密码。")
            config = {"url": url.group(0), "label": target.replace(url.group(0), "").strip()}
        if kind == "weather" and not target:
            return CommandResult(True, "天气监控需要地点，例如：监控天气 北京。")
        try:
            prepared = prepare_life_monitor(kind, config, sender_id, interval)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"生活监控草稿未创建：{exc}")
    if sender_id and lowered in {"查看生活监控", "生活监控", "监控列表", "我的监控"}:
        return CommandResult(True, life_monitor_list(sender_id))
    life_status_match = re.fullmatch(r"(?:监控状态|生活监控状态)\s*([Ll][0-9A-Za-z]{4,8})", normalized)
    if sender_id and life_status_match:
        return CommandResult(True, life_monitor_status(life_status_match.group(1), sender_id))
    life_cancel_match = re.fullmatch(r"(?:取消监控|停止监控)\s*([Ll][0-9A-Za-z]{4,8})", normalized)
    if sender_id and life_cancel_match:
        return CommandResult(True, cancel_monitor(life_cancel_match.group(1), sender_id))
    if sender_id and normalized.startswith("保存联系人"):
        try:
            prepared = prepare_contact_from_text(normalized, sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"联系人候选未创建：{exc}\n请使用：\n保存联系人\n姓名：张三\n关系：项目伙伴\n邮箱：name@example.com")
    email_contact_match = re.fullmatch(r"(?:从邮件\s*)?([Ii][0-9A-Za-z]{4,8})\s*(?:提取|保存为|加入)联系人", normalized)
    if sender_id and email_contact_match:
        try:
            prepared = prepare_contact_from_email(email_contact_match.group(1), sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"邮件联系人候选未创建：{exc}")
    if sender_id and normalized.startswith("从会议提取联系人"):
        try:
            prepared = prepare_contacts_from_meeting(normalized.split("\n", 1)[1] if "\n" in normalized else "", sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"会议联系人候选未创建：{exc}")
    if sender_id and lowered in {"查看联系人", "联系人列表", "我的联系人"}:
        return CommandResult(True, contact_list(sender_id))
    contact_detail_match = re.fullmatch(r"联系人(?:详情)?\s*([Pp][0-9A-Za-z]{4,8})", normalized)
    if sender_id and contact_detail_match:
        return CommandResult(True, contact_detail(contact_detail_match.group(1), sender_id))
    contact_update_match = re.fullmatch(r"修改联系人\s*([Pp][0-9A-Za-z]{4,8})([\s\S]+)", normalized)
    if sender_id and contact_update_match:
        try:
            prepared = prepare_contact_update(contact_update_match.group(1), contact_update_match.group(2), sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"联系人修改草稿未创建：{exc}")
    contact_delete_match = re.fullmatch(r"删除联系人\s*([Pp][0-9A-Za-z]{4,8})", normalized)
    if sender_id and contact_delete_match:
        try:
            prepared = prepare_contact_delete(contact_delete_match.group(1), sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"联系人删除草稿未创建：{exc}")
    follow_up_match = re.fullmatch(r"(?:生成|写)?(?:联系人)?跟进(?:消息)?草稿\s*([Pp][0-9A-Za-z]{4,8})", normalized)
    if sender_id and follow_up_match:
        return CommandResult(True, follow_up_draft(follow_up_match.group(1), sender_id))
    upload_status_match = re.fullmatch(r"(?:文件(?:任务)?(?:状态|进度)|查看文件任务)\s*([Ff][0-9A-Za-z]{4,8})", normalized)
    if sender_id and upload_status_match:
        return CommandResult(True, upload_session_status(upload_status_match.group(1), sender_id))
    if sender_id and lowered in {"查看邮件", "我的邮件", "邮件列表", "最近邮件"}:
        return CommandResult(True, email_list(sender_id))
    inbox_calendar_match = re.fullmatch(
        r"(?:把|将)邮件\s*([Ii][0-9A-Za-z]{4,8})\s*(?:转为|转换为|加入|创建)(?:一个)?(?:日程|日历)", normalized
    )
    if sender_id and inbox_calendar_match:
        try:
            prepared = prepare_inbox_calendar(inbox_calendar_match.group(1), sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"邮件日程草稿未创建：{exc}")
    inbox_reply_match = re.fullmatch(
        r"回复邮件\s*([Ii][0-9A-Za-z]{4,8})\s*([\s\S]+)", normalized
    )
    if sender_id and inbox_reply_match:
        try:
            prepared = prepare_inbox_reply(inbox_reply_match.group(1), inbox_reply_match.group(2), sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            if "不接收回复" in str(exc):
                return CommandResult(True, f"回复草稿未创建：{exc}")
            return CommandResult(True, f"回复草稿未创建：{exc}\n请使用：\n回复邮件 I0001\n正文：这里填写回复内容")
    email_status_match = re.fullmatch(r"邮件(?:状态|详情)\s*([Ee][0-9A-Za-z]{4,8})", normalized)
    if sender_id and email_status_match:
        return CommandResult(True, email_status(email_status_match.group(1), sender_id))
    email_cancel_match = re.fullmatch(r"(?:请)?(?:帮我)?取消邮件\s*([Ee][0-9A-Za-z]{4,8})", normalized)
    if sender_id and email_cancel_match:
        code = email_cancel_match.group(1)
        existing = email_draft_by_code(code, sender_id)
        if existing and existing["status"] == "draft":
            _cancel(int(existing["task_id"]))
        reply, task_id = cancel_email(code, sender_id)
        return CommandResult(True, reply, task_id)
    if sender_id and is_email_send_request(normalized):
        try:
            prepared = prepare_email_send(normalized, sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(
                True,
                f"邮件草稿未创建：{exc}\n请使用：\n发送邮件\n收件人：name@example.com\n主题：测试主题\n正文：这里填写正文",
            )
    if sender_id and lowered in {"查看日程", "我的日程", "日程列表", "查看日历"}:
        return CommandResult(True, calendar_list(sender_id))
    if sender_id and lowered in {"今日日程", "今天的日程", "今天有什么安排"}:
        return CommandResult(True, calendar_agenda(sender_id, "today"))
    if sender_id and lowered in {"本周日程", "未来一周日程", "这周有什么安排"}:
        return CommandResult(True, calendar_agenda(sender_id, "week"))
    if sender_id and lowered in {"检查日程冲突", "检查时间冲突", "日程冲突"}:
        return CommandResult(True, calendar_conflicts(sender_id, "week"))
    if sender_id and ("空闲时间" in normalized or "空闲时段" in normalized):
        return CommandResult(True, suggest_free_slots(sender_id, normalized))
    if sender_id and re.fullmatch(r"(?:请)?(?:帮我)?取消(?:日程|日历)\s*(?:新的)?C编号", normalized, re.I):
        return CommandResult(True, "请把“新的C编号”替换为微信刚返回的真实编号，例如：取消日程 C0004。本次没有取消或创建任何日程。")
    calendar_status_match = re.fullmatch(r"(?:日程|日历)(?:状态|详情)\s*([Cc][0-9A-Za-z]{4,8})", normalized)
    if sender_id and calendar_status_match:
        return CommandResult(True, calendar_status(calendar_status_match.group(1), sender_id))
    calendar_cancel_match = re.fullmatch(r"(?:请)?(?:帮我)?取消(?:日程|日历)\s*([Cc][0-9A-Za-z]{4,8})", normalized)
    if sender_id and calendar_cancel_match:
        try:
            prepared = prepare_calendar_cancel(calendar_cancel_match.group(1), sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"取消日程草稿未创建：{exc}")
    calendar_update_match = re.fullmatch(
        r"(?:请)?(?:帮我)?修改(?:日程|日历)\s*([Cc][0-9A-Za-z]{4,8})\s*(?:为|成)\s*(.+)", normalized, re.S
    )
    if sender_id and calendar_update_match:
        try:
            prepared = prepare_calendar_update(
                calendar_update_match.group(1), calendar_update_match.group(2), sender_id
            )
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"日程修改草稿未创建：{exc}\n请提供新的未来时间、标题和可选时长。")
    if sender_id and is_calendar_creation_request(normalized):
        try:
            prepared = prepare_calendar_event(normalized, sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"日程草稿未创建：{exc}\n请提供明确的未来时间、标题和可选时长。")
    reminder_status_match = re.fullmatch(r"(?:提醒(?:状态|详情)?|查看提醒)\s*([Rr][0-9A-Za-z]{4,8})", normalized)
    if sender_id and reminder_status_match:
        return CommandResult(True, reminder_status(reminder_status_match.group(1), sender_id))
    reminder_cancel_match = re.fullmatch(r"(?:请)?(?:帮我)?取消提醒\s*([Rr][0-9A-Za-z]{4,8})", normalized)
    if sender_id and reminder_cancel_match:
        return CommandResult(True, cancel_wechat_reminder(reminder_cancel_match.group(1), sender_id))
    reminder_retry_match = re.fullmatch(r"(?:请)?(?:帮我)?重试提醒\s*([Rr][0-9A-Za-z]{4,8})", normalized)
    if sender_id and reminder_retry_match:
        return CommandResult(True, retry_wechat_reminder(reminder_retry_match.group(1), sender_id))
    reminder_update_match = re.fullmatch(
        r"(?:请)?(?:帮我)?修改提醒\s*([Rr][0-9A-Za-z]{4,8})\s*(?:为|成)?\s*(.+)", normalized
    )
    if sender_id and reminder_update_match:
        try:
            prepared = prepare_wechat_reminder_update(
                reminder_update_match.group(1), reminder_update_match.group(2), sender_id
            )
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"提醒修改草稿未创建：{exc}")
    if sender_id and is_reminder_creation_request(normalized):
        try:
            prepared = prepare_wechat_reminder(normalized, sender_id)
            return CommandResult(True, prepared["response"], int(prepared["task_id"]))
        except ValueError as exc:
            return CommandResult(True, f"提醒草稿未创建：{exc}\n请补充明确的未来时间和提醒内容。")
    return CommandResult(False)
