from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

from core.database import (
    daily_recommendations,
    clear_feedback,
    acknowledge_event,
    adapter_executions,
    acceptance_checks,
    acknowledged_events,
    delete_task,
    delete_user_memory,
    get_interests,
    get_user_memory,
    initialise,
    monitor_events,
    pending_events,
    pending_confirmation_requests,
    confirm_confirmation_request,
    record_feedback,
    recent_automation_runs,
    recent_channel_audits,
    recent_wechat_jobs_all,
    recent_reminders_all,
    recent_life_monitors_all,
    recent_contacts_all,
    recent_wechat_upload_sessions_all,
    recent_calendar_events_all,
    recent_email_drafts_all,
    coordination_steps,
    recent_personal_tasks_all,
    workflow_checkpoints,
    recent_tasks,
    recommendation_dates,
    set_interests,
    set_acceptance_check,
    set_user_memory,
    unwatch_repository,
    watch_repository,
    watched_repositories,
    task_events,
)
from core.github import health_assessment, repository_details
from core.monitoring import check_watched_repositories
from core.channels import handle_incoming_message
from core.recommendations import get_daily_recommendations
from core.portable_memory import export_memory
from core.orchestrator import run_personal_task
from core.tasks import authorize_external_action_task, cancel_external_action_task, run_calendar_ics_draft_task, run_uploaded_document_summary_task
from core.adapter_config import adapter_configuration_status
from core.acceptance import build_acceptance_report
from core.tool_readiness import build_tool_readiness_report
from core.service_health import acknowledge_tunnel_update, latest_service_snapshot, monitor_once

st.set_page_config(page_title="GitHub 研究员 Agent", page_icon="🧭", layout="wide")
initialise()

st.title("🧭 GitHub 研究员 Agent")
st.caption("面向 AI Agent、Python、自动化与工程实践的个人研究助手")

with st.sidebar:
    st.header("你的兴趣画像")
    interests = st.text_area("推荐与研究会优先参考它", value=get_interests(), height=120)
    if st.button("保存兴趣"):
        set_interests(interests)
        st.success("已保存")
    st.divider()
    with st.expander("外部适配器状态"):
        st.caption("只显示安全状态，不显示或保存任何密钥。适配器未配置时不会尝试连接外部账户。")
        status_icons = {"disabled": "○", "incomplete": "⚠", "invalid": "⚠", "not_implemented": "○", "ready": "✅"}
        for adapter_status in adapter_configuration_status():
            st.write(f"{status_icons[adapter_status.status]} {adapter_status.label}：{adapter_status.message}")
    st.divider()
    st.subheader("已关注")
    watched = watched_repositories()
    if watched:
        for repo in watched:
            name, remove = st.columns([4, 1])
            name.markdown(f"[{repo['full_name']}]({repo['url']})")
            if remove.button("移除", key=f"unwatch-{repo['full_name']}"):
                unwatch_repository(repo["full_name"])
                st.rerun()
    else:
        st.caption("让 Agent ‘关注 owner/repo’后会显示在这里。")

tab_chat, tab_specialists, tab_channel, tab_recommend, tab_compare, tab_monitor, tab_notifications, tab_history, tab_tasks, tab_personal_tasks, tab_reminders, tab_contacts, tab_service, tab_acceptance, tab_memory = st.tabs(["和 Agent 对话", "本地专员", "通道模拟", "每日推荐", "项目对比", "关注监控", "通知中心", "情报历史", "任务历史", "个人任务", "提醒中心", "联系人", "服务状态", "验收中心", "记忆管理"])
with tab_chat:
    st.info("可试试：‘找最近值得看的 Python 自动化项目’、‘评估 https://github.com/owner/repo’、‘关注 owner/repo’。")
    prompt = st.chat_input("交给 GitHub 研究员一个任务")
    if prompt:
        with st.chat_message("user"):
            st.write(prompt)
        with st.chat_message("assistant"):
            with st.spinner("正在检索与分析…"):
                task = run_personal_task(prompt, entrypoint="web")
                st.markdown(task["response"])
                worker = task["trace"].get("worker") or "未匹配专员"
                st.caption(f"任务 #{task['task_id'] or '未创建'} · 专员：{worker} · {task['trace']['mode']} · 工具：{', '.join(task['trace']['tools_used']) or '未调用'}")

with tab_specialists:
    st.info("这些专员只分析你主动粘贴的文本，不读取微信、录音、本地文件或云端账户；结果为本地只读草稿。")
    specialist_choice = st.selectbox("选择专员", ["会议纪要", "群消息摘要", "文本/文档摘要", "任务规划", "日程/提醒草稿", "个人知识候选", "决策比较", "文件整理预览", "健康习惯", "学习计划"])
    specialist_goal = {
        "会议纪要": "整理会议纪要",
        "群消息摘要": "总结群消息",
        "文本/文档摘要": "生成文档摘要",
        "任务规划": "制定计划",
        "日程/提醒草稿": "安排日程",
        "个人知识候选": "保存偏好",
        "决策比较": "帮我决策",
        "文件整理预览": "整理文件",
        "健康习惯": "制定健康习惯",
        "学习计划": "制定学习计划",
    }[specialist_choice]
    source_text = st.text_area("粘贴需要分析的文本", height=240, placeholder="例如：会议记录、从群聊中复制的消息，或一段文档内容。")
    uploaded_document = None
    if specialist_choice == "文本/文档摘要":
        uploaded_document = st.file_uploader("或主动上传文档（.txt / .md / .csv / .log 最大 1 MB；.pdf / .docx 最大 5 MB）", type=["txt", "md", "csv", "log", "pdf", "docx"])
        st.caption("上传文档只在本次摘要中只读处理；PDF 最多 30 页，暂不支持扫描件/图片型 PDF。不扫描电脑目录，不保存原始文件字节；摘要结果会保留在任务历史。")
    if specialist_choice == "日程/提醒草稿":
        st.divider()
        st.subheader("生成 .ics 日历草稿")
        st.caption("这是可下载的本地草稿，不会登录、连接或创建任何外部日历。导入日历软件由你自行决定。")
        ics_title = st.text_input("日程标题", key="ics-title")
        ics_description = st.text_area("说明（可选）", key="ics-description", height=80)
        ics_date = st.date_input("日期", key="ics-date")
        start_column, end_column = st.columns(2)
        ics_start = start_column.time_input("开始时间", key="ics-start")
        ics_end = end_column.time_input("结束时间", key="ics-end")
        if st.button("生成 .ics 草稿", key="generate-ics", disabled=not ics_title.strip()):
            try:
                timezone = ZoneInfo("Asia/Shanghai")
                starts_at = datetime.combine(ics_date, ics_start, tzinfo=timezone)
                ends_at = datetime.combine(ics_date, ics_end, tzinfo=timezone)
                draft_task = run_calendar_ics_draft_task(ics_title, starts_at, ends_at, ics_description)
                st.session_state["calendar_ics_draft"] = draft_task
                st.success(draft_task["response"])
            except Exception as exc:
                st.error(f"无法生成日历草稿：{exc}")
        calendar_ics_draft = st.session_state.get("calendar_ics_draft")
        if calendar_ics_draft:
            st.download_button(
                "下载 .ics 草稿",
                data=calendar_ics_draft["content"],
                file_name=calendar_ics_draft["filename"],
                mime="text/calendar",
                key="download-ics",
            )
            st.caption(f"任务 #{calendar_ics_draft['task_id']} · 不含外部日历写入")
    can_submit = bool(source_text.strip() or uploaded_document is not None)
    if st.button("生成本地草稿", type="primary", disabled=not can_submit):
        try:
            with st.spinner("正在进行本地只读整理…"):
                task = (
                    run_uploaded_document_summary_task(uploaded_document.name, uploaded_document.getvalue())
                    if uploaded_document is not None
                    else run_personal_task(specialist_goal, entrypoint="web_specialists", text=source_text)
                )
            st.markdown(task["response"])
            worker = task["trace"].get("worker") or ", ".join(task["trace"]["tools_used"])
            st.caption(f"任务 #{task['task_id']} · 专员/工具：{worker} · {task['trace']['mode']}")
        except Exception as exc:
            st.error(f"本地专员任务失败：{exc}")

with tab_channel:
    st.info("这是未来消息通道的本地模拟器：仅接受本机 owner 的输入，不连接、登录或控制个人微信，也不会向外发送消息。")
    simulated_message = st.text_area("模拟一条来自你的消息", key="simulated_message", height=100)
    if st.button("通过本地通道提交", disabled=not simulated_message.strip()):
        try:
            with st.spinner("正在通过本地通道执行任务…"):
                reply = handle_incoming_message("local_simulator", "owner", simulated_message)
            st.success(f"本地通道任务 #{reply.task_id} 已完成（{reply.mode}）")
            st.markdown(reply.text)
        except Exception as exc:
            st.error(f"本地通道任务失败：{exc}")
    audits = recent_channel_audits(10)
    if audits:
        st.caption("通道审计（仅记录通道、匿名身份指纹、结果和任务编号，不保存消息正文）")
        for audit in audits:
            task_label = f" · 任务 #{audit['task_id']}" if audit["task_id"] else ""
            st.write(f"- {audit['created_at'][:16]} · {audit['channel']} · {audit['outcome']}{task_label}")

with tab_recommend:
    st.write("每日固定推荐 3 个项目：按兴趣、活跃度、社区信号、反馈和近两周去重评分。同一天的结果会保持稳定。")
    if st.button("生成今日推荐", type="primary"):
        with st.spinner("正在检索 GitHub…"):
            st.session_state["daily_recommendations"] = get_daily_recommendations()
    recommendations = st.session_state.get("daily_recommendations", [])
    if recommendations:
        watched_names = {item["full_name"] for item in watched_repositories()}
        for item in recommendations:
            repo = item["repository"]
            health = health_assessment(repo)
            st.markdown(f"### [{repo['full_name']}]({repo['url']})")
            st.write(repo['description'])
            st.caption(f"推荐分 {item['score']} · ⭐ {repo['stars']} · {repo['language']} · {health['level']} · 更新：{repo['updated_at'][:10]}")
            st.write(f"推荐理由：{item['rationale']}")
            like, skip, seen, follow = st.columns(4)
            if like.button("喜欢", key=f"like-{repo['full_name']}"):
                record_feedback(repo["full_name"], "liked")
                st.success("已记录：会增加相似项目的优先级。")
            if skip.button("不感兴趣", key=f"skip-{repo['full_name']}"):
                record_feedback(repo["full_name"], "not_interested")
                st.success("已记录：后续会避开相似项目。")
            if seen.button("已看", key=f"seen-{repo['full_name']}"):
                record_feedback(repo["full_name"], "seen")
                st.success("已记录：近期推荐会避免重复。")
            if repo["full_name"] in watched_names:
                follow.button("已关注", key=f"follow-{repo['full_name']}", disabled=True)
            elif follow.button("关注并监控", key=f"follow-{repo['full_name']}"):
                watch_repository(repo["full_name"], repo["url"], "来自每日推荐")
                st.success("已加入关注监控：后续会检查 Release、活动和高风险安全公告。")
                st.rerun()

with tab_compare:
    st.write("基于 GitHub 公开事实并排比较两个项目，不会调用模型或修改任何仓库。")
    left, right = st.columns(2)
    first_repository = left.text_input("项目 A", placeholder="例如 pydantic/pydantic-ai")
    second_repository = right.text_input("项目 B", placeholder="例如 langchain-ai/langgraph")
    if st.button("开始对比", type="primary", disabled=not (first_repository.strip() and second_repository.strip())):
        try:
            with st.spinner("正在读取 GitHub 公开信息…"):
                task = run_personal_task(f"对比 {first_repository} 和 {second_repository}", entrypoint="web_compare")
                comparison = task["comparison"]
            rows = []
            for item in comparison["repositories"]:
                repository, health = item["repository"], item["health"]
                rows.append(
                    {
                        "项目": repository["full_name"],
                        "链接": repository["url"],
                        "语言": repository["language"],
                        "Star": repository["stars"],
                        "许可证": repository["license"],
                        "最近更新": repository["updated_at"][:10],
                        "健康分": health["score"],
                        "简介": repository["description"],
                    }
                )
            st.table(rows)
            st.info(comparison["recommendation"])
            st.caption(f"任务 #{task['task_id']} · 专员：{task['trace']['worker']}")
        except Exception as exc:
            st.error(f"项目对比失败：{exc}")

with tab_monitor:
    st.write("监控已关注仓库的最新 Release 和代码活动。首次检查只建立基线，不会产生提醒。")
    repository_name = st.text_input("添加关注仓库", placeholder="例如 langchain-ai/langgraph")
    add, check = st.columns(2)
    if add.button("添加关注", disabled=not repository_name.strip()):
        try:
            repo = repository_details(repository_name.strip().strip("/"))
            watch_repository(repo["full_name"], repo["url"])
            st.success(f"已关注 {repo['full_name']}。")
            st.rerun()
        except Exception as exc:
            st.error(f"无法添加该仓库：{exc}")
    if check.button("立即检查更新", type="primary"):
        if not watched_repositories():
            st.warning("请先添加至少一个关注仓库。")
        else:
            try:
                with st.spinner("正在检查 GitHub 更新…"):
                    events = check_watched_repositories()
                if events:
                    st.success(f"发现 {len(events)} 条新事件。")
                else:
                    st.info("检查完成：没有新的 Release 或活动变化。首次检查只会建立基线。")
            except Exception as exc:
                st.error(f"监控检查失败：{exc}")
    events = monitor_events()
    if events:
        st.subheader("事件历史")
        for event in events:
            st.markdown(f"**{event['repository']} · {event['title']}**")
            st.caption(f"{event['details']} · 记录于 {event['created_at'][:16]}")
            if event["url"]:
                st.markdown(f"[查看 GitHub 公告]({event['url']})")
    runs = recent_automation_runs(3)
    if runs:
        st.subheader("最近自动运行")
        for run in runs:
            icon = "✅" if run["status"] == "success" else "❌" if run["status"] == "failed" else "⏳"
            st.caption(f"{icon} {run['summary'] or '正在运行'} · {run['started_at'][:16]}")

with tab_notifications:
    st.write("这里是统一的本地待投递事件队列。当前仅供网页预览；未来接入微信后，发送适配器会从这里读取并在成功后标记投递。")
    outbox = pending_events()
    if not outbox:
        st.info("暂无待投递事件。新的监控事件会自动进入这里。")
    for event in outbox:
        level = {"info": "ℹ️", "warning": "⚠️", "critical": "🚨"}[event["severity"]]
        st.markdown(f"{level} **{event['title']}**")
        st.caption(f"来源：{event['source']} · 类型：{event['event_type']} · 待投递 · {event['created_at'][:16]}")
        st.markdown(event["details"])
        if event["url"]:
            st.markdown(f"[查看详情]({event['url']})")
        if st.button("标记已读（不再等待外部投递）", key=f"acknowledge-{event['id']}"):
            acknowledge_event(event["id"])
            st.rerun()
    read_events = acknowledged_events(5)
    if read_events:
        with st.expander(f"已读通知（{len(read_events)}）"):
            for event in read_events:
                st.write(f"- {event['title']} · {event['created_at'][:16]}")

with tab_history:
    st.write("查看已生成的日报快照和自动任务执行详情。历史查询不会重新请求 GitHub。")
    dates = recommendation_dates()
    if dates:
        selected_date = st.selectbox("选择日报日期", dates)
        st.subheader(f"{selected_date} 的推荐")
        for item in daily_recommendations(selected_date):
            repo = json.loads(item["repository_json"])
            st.markdown(f"**#{item['rank']} [{repo['full_name']}]({repo['url']})** · 推荐分 {item['score']}")
            st.caption(item["rationale"])
    else:
        st.info("还没有日报。运行每日任务或在“每日推荐”页生成今天的推荐。")

    st.subheader("自动任务详情")
    runs = recent_automation_runs(10)
    if not runs:
        st.caption("还没有自动任务记录。")
    for run in runs:
        icon = "✅" if run["status"] == "success" else "❌" if run["status"] == "failed" else "⏳"
        with st.expander(f"{icon} {run['started_at'][:16]} · {run['summary'] or '正在运行'}"):
            checkpoints = workflow_checkpoints(run["id"])
            if checkpoints:
                st.caption("工作流检查点")
                for checkpoint in checkpoints:
                    status = {"completed": "完成", "running": "执行中", "failed": "失败"}.get(checkpoint["status"], checkpoint["status"])
                    st.write(f"- {checkpoint['step_name']}：{status} · {checkpoint['updated_at'][:16]}")
            if run["status"] == "success" and run["details"]:
                details = json.loads(run["details"])
                st.write("推荐项目：", ", ".join(details.get("recommendations", [])) or "无")
                st.write(f"监控事件：{len(details.get('events', []))} 条")
            elif run["details"]:
                st.code(run["details"], language=None)

with tab_tasks:
    st.write("每个 Agent 请求都有独立状态、权限级别、工具证据和结果记录。")
    email_drafts = recent_email_drafts_all(10)
    if email_drafts:
        st.subheader("微信邮件任务")
        st.caption("显示收件人、主题和状态用于审计；不显示正文、确认码、授权码或 SMTP 会话信息。")
        email_labels = {"draft": "等待确认", "sending": "正在发送", "sent": "SMTP 已接受", "failed": "失败", "cancelled": "已取消"}
        for email in email_drafts:
            st.write(
                f"- **{email['short_code']}** · {email_labels.get(email['status'], email['status'])}"
                f" · {email['recipient']} · {email['subject']} · 尝试 {email['attempts']} 次 · 内部任务 #{email['task_id']}"
            )
        st.divider()
    calendar_events = recent_calendar_events_all(10)
    if calendar_events:
        st.subheader("微信日程文件")
        st.caption("这里只显示日程内容和状态，不显示微信身份、确认码、下载令牌或 ICS 文件内容。")
        calendar_labels = {"draft": "等待确认", "created": "等待下载", "downloaded": "已下载", "cancelled": "已取消"}
        for event in calendar_events:
            try:
                starts_at = datetime.fromisoformat(event["starts_at"]).astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M")
            except (TypeError, ValueError):
                starts_at = "时间未知"
            st.write(
                f"- **{event['short_code']}** · {calendar_labels.get(event['status'], event['status'])}"
                f" · {starts_at} · {event['title']} · 内部任务 #{event['task_id']}"
            )
        st.divider()
    file_sessions = recent_wechat_upload_sessions_all(10)
    if file_sessions:
        st.subheader("微信文件任务")
        st.caption("这里只显示文件名和处理状态，不显示微信身份、上传令牌或原文件内容。")
        file_status_labels = {"pending": "等待上传", "processing": "正在总结", "completed": "已完成", "failed": "失败", "expired": "已过期"}
        for session in file_sessions:
            linked_task = f" · 内部任务 #{session['task_id']}" if session["task_id"] else ""
            st.write(f"- **{session['short_code']}** · {file_status_labels.get(session['status'], session['status'])} · 推送 {session['delivery_status']} · {session['filename'] or '尚未选择文件'}{linked_task}")
        st.divider()
    wechat_jobs = recent_wechat_jobs_all(10)
    if wechat_jobs:
        st.subheader("微信任务票据")
        st.caption("这里只显示短编号和运行状态，不显示微信身份、消息键或请求正文。")
        job_status_labels = {
            "queued": "等待处理",
            "running": "处理中",
            "cancellation_requested": "请求取消",
            "completed": "已完成",
            "failed": "失败",
            "cancelled": "已取消",
        }
        for job in wechat_jobs:
            linked_task = f" · 内部任务 #{job['task_id']}" if job["task_id"] else ""
            st.write(
                f"- **{job['short_code']}** · {job_status_labels.get(job['status'], job['status'])}"
                f" · 尝试 {job['attempts']} 次 · 推送 {job['delivery_status']}{linked_task}"
            )
        st.divider()
    tasks = recent_tasks()
    if not tasks:
        st.info("还没有 Agent 任务。请在“和 Agent 对话”页发起一个研究请求。")
    for task in tasks:
        icon = "✅" if task["status"] == "completed" else "❌" if task["status"] == "failed" else "🚫" if task["status"] == "cancelled" else "🛂" if task["status"] == "awaiting_confirmation" else "🧩" if task["status"] == "authorized_pending_adapter" else "⏳"
        with st.expander(f"{icon} 任务 #{task['id']} · {task['task_type']} · {task['created_at'][:16]}"):
            st.write(f"请求：{task['user_request']}")
            status_label = {"completed": "已完成", "failed": "失败", "cancelled": "已取消", "awaiting_confirmation": "等待你的确认", "authorized_pending_adapter": "已授权，等待适配器", "running": "执行中"}.get(task["status"], task["status"])
            st.caption(f"状态：{status_label} · 权限：{task['permission_level']}")
            if task["result"]:
                st.markdown(task["result"])
            if task["error"]:
                st.error(task["error"])
            for confirmation in pending_confirmation_requests(task["id"]):
                plan = json.loads(confirmation["plan_json"])
                st.warning("该操作尚未执行。确认前请核对：")
                if confirmation["expires_at"]:
                    st.caption(f"确认码有效至：{confirmation['expires_at'][:16]} UTC")
                for step in plan["steps"]:
                    st.write(f"- {step}")
                entered_code = st.text_input("输入确认码以授权", key=f"confirmation-code-{confirmation['id']}")
                if st.button("明确确认授权", key=f"confirm-{confirmation['id']}"):
                    try:
                        confirmed = confirm_confirmation_request(confirmation["id"], entered_code)
                        response = authorize_external_action_task(task["id"], confirmed["action_kind"])
                        st.success(response)
                        st.rerun()
                    except (PermissionError, ValueError) as exc:
                        st.error(str(exc))
                if st.button("取消此操作草稿", key=f"cancel-{confirmation['id']}"):
                    try:
                        st.info(cancel_external_action_task(task["id"], confirmation["id"]))
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
            executions = adapter_executions(task["id"])
            if executions:
                st.caption("适配器审计")
                for execution in executions:
                    st.write(f"- {execution['created_at'][:16]} · {execution['adapter_id']} · {execution['action_kind']} · {execution['status']}")
                    st.code(execution["evidence_json"], language="json")
            coordinated = coordination_steps(task["id"])
            if coordinated:
                st.caption("多专员执行图")
                coordination_labels = {"pending": "等待", "running": "执行中", "completed": "完成", "failed": "失败", "blocked": "依赖阻塞"}
                for step in coordinated:
                    child = f" · 子任务 #{step['child_task_id']}" if step["child_task_id"] else ""
                    dependency = f" · 依赖 {step['depends_on']}" if step["depends_on"] != "[]" else ""
                    st.write(
                        f"- 步骤 {step['step_index']} · {step['worker_name']} · "
                        f"{coordination_labels.get(step['status'], step['status'])}{child}{dependency}"
                    )
                    if step["error"]:
                        st.error(step["error"])
            st.caption("执行记录")
            for event in task_events(task["id"]):
                st.write(f"- {event['created_at'][:16]} · {event['event_type']} · {event['details']}")

with tab_personal_tasks:
    st.write("个人任务只有在微信或网页确认草稿后才会进入正式列表；此页面不显示微信身份。")
    personal_tasks = recent_personal_tasks_all(100)
    visible_tasks = [item for item in personal_tasks if item["status"] != "draft"]
    if not visible_tasks:
        st.info("目前没有已确认的个人任务。可在微信发送“添加任务”或“把刚才会议纪要里的行动项加入任务中心”。")
    task_status_labels = {"active": "进行中", "completed": "已完成", "cancelled": "已取消"}
    priority_labels = {"high": "高", "normal": "普通", "low": "低"}
    for item in visible_tasks:
        if item["due_at"]:
            try:
                due_label = datetime.fromisoformat(item["due_at"]).astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M")
            except (TypeError, ValueError):
                due_label = "时间无效"
        else:
            due_label = "未明确"
        icon = "✅" if item["status"] == "completed" else "🚫" if item["status"] == "cancelled" else "📌"
        with st.expander(f"{icon} {item['short_code']} · {item['title']}"):
            st.write(f"状态：{task_status_labels.get(item['status'], item['status'])}")
            st.write(f"负责人：{item['owner'] or '未明确'} · 截止：{due_label} · 优先级：{priority_labels.get(item['priority'], item['priority'])}")
            st.caption(f"来源：{item['source_type']} · 录入任务 #{item['capture_task_id']} · 依赖：{item['dependencies']}")

with tab_reminders:
    st.write("微信提醒采用北京时间、明确确认和本地持久队列。此页面不显示微信身份。")
    reminders = recent_reminders_all(30)
    if not reminders:
        st.info("目前没有提醒。可在微信发送“20分钟后提醒我休息一下”。")
    reminder_labels = {
        "draft": "等待确认", "scheduled": "已安排", "delivering": "正在推送", "retrying": "等待重试",
        "delivered": "已送达", "failed": "失败", "cancelled": "已取消",
    }
    for reminder in reminders:
        try:
            local_time = datetime.fromisoformat(reminder["remind_at"]).astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M")
        except (TypeError, ValueError):
            local_time = "时间未知"
        icon = "✅" if reminder["status"] == "delivered" else "❌" if reminder["status"] == "failed" else "🚫" if reminder["status"] == "cancelled" else "⏰"
        with st.expander(f"{icon} {reminder['short_code']} · {reminder_labels.get(reminder['status'], reminder['status'])} · {local_time}"):
            st.write(f"内容：{reminder['content']}")
            st.caption(f"内部任务 #{reminder['task_id']} · 推送尝试 {reminder['attempts']} 次")
            if reminder["last_error"]:
                st.error(reminder["last_error"])
    st.divider()
    st.subheader("生活监控")
    st.caption("只显示监控类型和运行状态，不显示微信身份、完整配置或网页正文。")
    life_monitors = recent_life_monitors_all(30)
    if not life_monitors:
        st.info("目前没有生活监控。可在微信发送“监控天气 北京”。")
    life_labels = {"draft": "等待确认", "active": "运行中", "checking": "检查中", "failed": "已暂停", "cancelled": "已取消"}
    for monitor in life_monitors:
        icon = "✅" if monitor["status"] == "active" else "❌" if monitor["status"] == "failed" else "🚫" if monitor["status"] == "cancelled" else "⏳"
        with st.expander(f"{icon} {monitor['short_code']} · {monitor['title']} · {life_labels.get(monitor['status'], monitor['status'])}"):
            st.write(f"频率：每 {monitor['interval_minutes']} 分钟")
            st.write(f"最近结果：{monitor['last_summary'] or '尚未建立基线'}")
            st.caption(f"内部任务 #{monitor['task_id']} · 连续失败 {monitor['consecutive_failures']} 次 · 下次检查 {monitor['next_check_at'][:16]} UTC")

with tab_contacts:
    st.write("只展示已确认联系人及跟进状态；候选在确认前不会出现，页面不显示邮箱和微信身份。")
    contacts = recent_contacts_all(50)
    if not contacts:
        st.info("目前没有已确认联系人。可在微信发送“保存联系人”并填写姓名、关系和邮箱。")
    for contact in contacts:
        with st.expander(f"👤 {contact['short_code']} · {contact['name']} · {contact['relationship'] or '关系未明确'}"):
            st.write(f"最近沟通：{contact['last_contact_at'] or '未记录'}")
            st.write(f"跟进时间：{contact['follow_up_at'] or '未设置'}")
            st.caption(f"来源：{contact['source_type']} · 版本 {contact['version']} · 更新 {contact['updated_at'][:16]} UTC")

with tab_service:
    st.write("免费本地环境的网页、微信回调、临时隧道与断线检测状态。此页面不显示 Token、AppSecret 或微信身份。")
    if st.button("立即检查服务", key="refresh-service-health"):
        with st.spinner("正在检查本地与公网回调…"):
            monitor_once()
    service_snapshot = latest_service_snapshot()
    st.caption(f"最近检查：{service_snapshot.get('checked_at', '尚未检查')}")
    service_columns = st.columns(max(1, len(service_snapshot.get("components", {}))))
    for column, component in zip(service_columns, service_snapshot.get("components", {}).values()):
        icon = "✅" if component["status"] == "ready" else "⚠️" if component["status"] == "unconfigured" else "❌"
        column.metric(component["label"], f"{icon} {component['status']}")
        column.caption(component["detail"])
    tunnel_state = service_snapshot.get("tunnel") or {}
    tunnel_url = str(tunnel_state.get("current_url") or "")
    if tunnel_url:
        st.code(f"{tunnel_url}/wechat/official/callback", language=None)
    else:
        st.warning("尚未记录临时隧道 URL。请运行 scripts/start_assistant.ps1。")
    if tunnel_state.get("backend_update_required"):
        st.error("临时公网 URL 已变化：必须把上方回调地址更新到公众号测试号后台，否则微信消息会断开。")
        if st.button("我已更新测试号回调", key="ack-tunnel-update"):
            acknowledge_tunnel_update()
            st.success("已确认更新。后台监控会继续验证签名回调。")
            st.rerun()
    st.info("一键启动：在项目目录运行 `powershell -ExecutionPolicy Bypass -File .\\scripts\\start_assistant.ps1`。")

with tab_acceptance:
    st.write("接入微信前的基础能力验收清单。自动检查由系统实时计算；人工验收必须由你完成实际体验后明确标记。")
    report = build_acceptance_report()
    automatic = [item for item in report if item.kind == "automatic"]
    manual = [item for item in report if item.kind == "manual"]
    passed_count = sum(item.status in {"passed", "accepted"} for item in report)
    st.metric("已满足验收项", f"{passed_count} / {len(report)}")
    st.subheader("自动检查")
    for item in automatic:
        icon = "✅" if item.status == "passed" else "❌"
        st.write(f"{icon} **{item.title}**：{item.detail}")
    st.subheader("受控工具接入就绪度")
    st.caption("此报告只评估本地边界；不会读取凭据、连接账户或将配置误报为可执行。")
    for item in build_tool_readiness_report():
        icon = "⛔" if item.status == "blocked" else "🟡"
        st.write(f"{icon} **{item.label}**：{item.summary}")
        st.caption(f"安全：{item.safety} 成本：{item.cost} 可靠性：{item.reliability}")
    st.subheader("人工验收")
    saved_checks = acceptance_checks()
    for item in manual:
        accepted = item.status == "accepted"
        icon = "✅" if accepted else "⬜"
        st.write(f"{icon} **{item.title}**：{item.detail}")
        note_key = f"acceptance-note-{item.key}"
        note = st.text_input("验收备注（可选）", value=saved_checks.get(item.key, {}).get("note", ""), key=note_key)
        if accepted:
            if st.button("撤销人工验收", key=f"revoke-{item.key}"):
                set_acceptance_check(item.key, "pending", note)
                st.rerun()
        elif st.button("我已实际验证", key=f"accept-{item.key}"):
            set_acceptance_check(item.key, "accepted", note)
            st.rerun()

with tab_memory:
    st.write("只有这里保存的明确偏好会作为长期记忆进入 Agent 上下文。你可以随时修改或删除。")
    memory_category = "collaboration_preferences"
    memory_content = st.text_area(
        "协作偏好与长期要求",
        value=get_user_memory(memory_category),
        height=180,
        help="最多取前 1200 个字符发送给模型，以控制上下文成本。",
    )
    save_memory, remove_memory = st.columns(2)
    if save_memory.button("保存长期记忆", type="primary"):
        try:
            set_user_memory(memory_category, memory_content)
            st.success("已保存。后续 Agent 任务会读取它。")
        except ValueError as exc:
            st.error(str(exc))
    if remove_memory.button("删除长期记忆"):
        delete_user_memory(memory_category)
        st.success("已删除。")
        st.rerun()
    if st.button("刷新便携记忆快照"):
        memory_file = export_memory()
        st.success(f"已更新 {memory_file.name}，可复制 memory 文件夹迁移。")

    st.divider()
    st.subheader("清理本地记录")
    st.caption("这些操作只删除本地 SQLite 数据，不影响 GitHub 或任何外部服务。")
    if st.button("清除所有项目反馈"):
        clear_feedback()
        st.success("已清除喜欢、不感兴趣和已看反馈。")
    tasks = recent_tasks()
    if tasks:
        task_ids = {f"#{task['id']} · {task['user_request'][:50]}": task["id"] for task in tasks}
        selected_task = st.selectbox("选择要删除的任务记录", list(task_ids))
        if st.button("删除选中的任务记录"):
            delete_task(task_ids[selected_task])
            st.success("任务记录已删除。")
            st.rerun()
