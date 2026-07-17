"""Task lifecycle shared by web, scheduled jobs, and future messaging adapters."""

from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timezone

from .agent import answer_with_trace
from .adapters.executor import execute_confirmed_action
from .adapters.local_text_import import read_uploaded_document
from .adapters.calendar_ics import create_calendar_ics_draft
from .adapters.web_search import WebSearchResult, search_web
from .comparison import compare_repositories, repository_names_from_text
from .conversation import respond_to_conversation
from .recommendations import get_daily_recommendations
from .web_research import collect_public_pages, synthesize_web_research
from .database import (
    complete_task,
    cancel_confirmation_request,
    cancel_task,
    create_confirmation_request,
    create_task,
    fail_task,
    mark_task_authorized_pending_adapter,
    publish_event,
    record_adapter_execution,
    record_task_event,
)
from .policy import authorize
from .source_quality import assess_source, deduplicate_search_results
from .specialists.contracts import SpecialistRequest, SpecialistResult
from .specialists.document_summary import DocumentSummarySpecialist
from .specialists.document_intelligence import analyze_document_intelligence

MAX_READ_ATTEMPTS = 2

NEWS_SIGNALS = ("新闻", "资讯", "发生了什么", "热点")
SEARCH_INSTRUCTION_WORDS = (
    "最值得关注的三点",
    "请",
    "帮我",
    "帮忙",
    "搜索",
    "查找",
    "查询",
    "总结",
    "今天",
    "最新",
    "实时",
    "新闻",
    "资讯",
    "说明",
    "有哪些",
    "有什么",
    "三点",
    "并",
)

FILE_OPERATION_PATTERNS = {
    "file_move": re.compile(r"(?:移动|归档)文件\s+(.+?)\s+(?:到|至)\s+(.+)$", re.IGNORECASE),
    "file_rename": re.compile(r"重命名文件\s+(.+?)\s+(?:为|成)\s+(.+)$", re.IGNORECASE),
}


def _web_search_query(user_request: str, mode: str) -> str:
    query = user_request
    for phrase in SEARCH_INSTRUCTION_WORDS:
        query = query.replace(phrase, " ")
    query = " ".join(re.sub(r"[^\w\u4e00-\u9fff+-]+", " ", query).split())
    if any(signal in user_request.casefold() for signal in (" ai ", "ai", "人工智能", "大模型")):
        query = f"人工智能 AI {query}".strip()
    return query[:120] or ("热点" if mode == "news" else user_request[:120])


def _render_web_results(query: str, results: list[WebSearchResult], mode: str) -> str:
    heading = "新闻搜索结果" if mode == "news" else "网页搜索结果"
    sections = [f"## {heading}", f"查询：{query}"]
    for index, item in enumerate(results, 1):
        metadata = " · ".join(part for part in (item.source, item.published_at) if part)
        details = f"\n   - {metadata}" if metadata else ""
        snippet = item.snippet or "搜索服务未提供摘要，请打开来源核对。"
        sections.append(f"{index}. [{item.title}]({item.url}){details}\n   - {snippet}")
    sections.append("以上是公开搜索索引返回的标题、摘要和链接；重要或高风险结论请打开原始来源再次核对。")
    return "\n\n".join(sections)


def run_web_research_task(user_request: str) -> dict:
    """Run a read-only public web search and preserve source-level evidence."""
    task_id = create_task("web_research", user_request, "read")
    mode = "news" if any(signal in user_request.casefold() for signal in NEWS_SIGNALS) else "text"
    plan = ["识别网页或新闻搜索意图", "调用只读公共搜索适配器", "返回来源链接并标记核验边界"]
    record_task_event(task_id, "started", f"已创建只读{mode}搜索任务。")
    try:
        for index, step in enumerate(plan, 1):
            record_task_event(task_id, "plan", f"{index}. {step}")
        search_query = _web_search_query(user_request, mode)
        record_task_event(task_id, "search_query", search_query)
        raw_results = search_web(search_query, mode=mode, max_results=5)
        results, duplicate_clusters = deduplicate_search_results(raw_results)
        if duplicate_clusters:
            record_task_event(task_id, "source_deduplication", json.dumps(duplicate_clusters, ensure_ascii=False))
        pages, page_failures = collect_public_pages(results)
        response, synthesis_mode = synthesize_web_research(user_request, results, pages, duplicate_clusters)
        if page_failures:
            record_task_event(task_id, "source_read_warning", "；".join(page_failures))
        evidence = [
            {"url": item.url, "title": item.title, "source_type": assess_source(item.url).category}
            for item in results
        ]
        record_task_event(task_id, "tool", f"web_search:{mode}")
        if pages:
            record_task_event(task_id, "tool", f"public_page_read:{len(pages)}")
        record_task_event(task_id, "verification", json.dumps(evidence, ensure_ascii=False))
        complete_task(task_id, response)
        record_task_event(task_id, "completed", "完成方式：read_only_web_search")
        publish_event("task", "completed", "info", f"网页搜索任务 #{task_id} 已完成", response[:500], f"task:completed:{task_id}")
        return {
            "task_id": task_id,
            "response": response,
            "trace": {
                "mode": synthesis_mode,
                "tools_used": [f"web_search:{mode}"] + (["public_page_read"] if pages else []),
            },
            "plan": plan,
            "sources": [item.to_dict() for item in results],
            "source_failures": page_failures,
            "duplicate_clusters": duplicate_clusters,
        }
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        fail_task(task_id, error)
        record_task_event(task_id, "failed", error)
        publish_event("task", "failed", "warning", f"网页搜索任务 #{task_id} 执行失败", error, f"task:failed:{task_id}")
        raise


def run_daily_recommendation_task(user_request: str) -> dict:
    """Return today's stable, feedback-aware GitHub recommendation snapshot."""
    task_id = create_task("daily_github_recommendation", user_request, "read")
    plan = ["读取兴趣与反馈", "生成或复用今日推荐快照", "核验项目链接、场景、风险和下一步"]
    record_task_event(task_id, "started", "已创建 GitHub 每日推荐任务。")
    try:
        for index, step in enumerate(plan, 1):
            record_task_event(task_id, "plan", f"{index}. {step}")
        recommendations = get_daily_recommendations()
        cards: list[str] = []
        for item in recommendations:
            repository = item["repository"]
            topics = repository.get("topics") or []
            description = repository.get("description") or "GitHub 未提供简介，请打开 README 核对。"
            searchable = " ".join(
                [repository.get("full_name", ""), description, repository.get("language") or "", *topics]
            ).lower()
            scenario_labels = []
            for keywords, label in (
                (("agent", "assistant", "llm", "mcp"), "Agent 能力开发"),
                (("automation", "workflow", "browser"), "自动化工作流"),
                (("search", "retrieval", "rag"), "搜索与知识检索"),
                (("frontend", "react", "next.js", "full-stack"), "前端或全栈应用"),
                (("backend", "api", "database", "server"), "后端服务"),
                (("productivity", "desktop", "note", "task"), "个人效率工具"),
            ):
                if any(keyword in searchable for keyword in keywords) and label not in scenario_labels:
                    scenario_labels.append(label)
            scenario = "、".join(scenario_labels[:3]) or f"{repository.get('language') or '软件工程'} 原型与工程调研"

            risk_parts: list[str] = []
            license_name = repository.get("license") or "未标注"
            if license_name in {"NOASSERTION", "未标注"}:
                risk_parts.append("许可证不明确，采用前必须核对仓库 LICENSE")
            else:
                risk_parts.append(f"许可证 {license_name}，仍需核对具体使用边界")
            if repository.get("stars", 0) < 300:
                risk_parts.append("社区规模较小，稳定性和维护持续性需验证")
            try:
                updated_at = datetime.fromisoformat(repository.get("updated_at", "").replace("Z", "+00:00"))
                days = max(0, (datetime.now(timezone.utc) - updated_at).days)
            except (TypeError, ValueError):
                days = 999
            if days > 90:
                risk_parts.append(f"约 {days} 天未更新，需检查维护状态")
            if len(risk_parts) == 1:
                risk_parts.append("推荐基于公开元数据，尚未完成源码级安全审计")

            next_step = "用 15 分钟检查 README、示例和最近 Issue；符合需求后再做最小原型，不直接接入主项目。"
            cards.append(
                f"### {item['rank']}. [{repository['full_name']}]({repository['url']})\n"
                f"- 简介：{description}\n"
                f"- 适用场景：{scenario}\n"
                f"- 推荐依据：推荐分 {item['score']}；{item['rationale']}\n"
                f"- 风险：{'；'.join(risk_parts)}\n"
                f"- 下一步：{next_step}"
            )
        response = "## 今日 GitHub 推荐\n\n" + ("\n\n".join(cards) if cards else "今天没有生成可核验的推荐项目。")
        record_task_event(task_id, "tool", "daily_recommendation_engine")
        record_task_event(task_id, "verification", f"已生成 {len(recommendations)} 个去重推荐项目。")
        complete_task(task_id, response)
        record_task_event(task_id, "completed", "完成方式：deterministic_daily_recommendation")
        return {
            "task_id": task_id,
            "response": response,
            "trace": {"mode": "daily_recommendation", "tools_used": ["daily_recommendation_engine"]},
            "plan": plan,
            "recommendations": recommendations,
        }
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        fail_task(task_id, error)
        record_task_event(task_id, "failed", error)
        raise


def run_general_conversation_task(user_request: str, sender_id: str = "") -> dict:
    """Run a no-side-effect conversation task with explicit tool boundaries."""
    task_id = create_task("general_conversation", user_request, "read")
    plan = ["识别问题是否需要实时资料或外部操作", "在可用能力边界内生成回答", "记录回答模式和工具使用情况"]
    record_task_event(task_id, "started", "已创建通用对话任务。")
    try:
        for index, step in enumerate(plan, 1):
            record_task_event(task_id, "plan", f"{index}. {step}")
        response, trace = respond_to_conversation(user_request, sender_id)
        record_task_event(task_id, "verification", f"回答模式：{trace['mode']}；工具调用：{len(trace['tools_used'])}")
        complete_task(task_id, response)
        record_task_event(task_id, "completed", "完成方式：general_conversation")
        return {"task_id": task_id, "response": response, "trace": trace, "plan": plan}
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        fail_task(task_id, error)
        record_task_event(task_id, "failed", error)
        raise


def prepare_external_action_task(user_request: str, permission_level: str, action_kind: str) -> dict:
    """Create an auditable, non-executing draft for a future external adapter."""
    if permission_level not in {"external", "irreversible"}:
        raise ValueError("Confirmation drafts require external or irreversible permission")
    task_id = create_task("external_action_draft", user_request, permission_level, "awaiting_confirmation")
    plan = {
        "action_kind": action_kind,
        "requested_goal": user_request,
        "steps": [
            "核对目标对象、账户、内容、时间与影响范围。",
            "展示此计划并等待用户输入确认码。",
            "确认后仅交给已接入且经过授权的适配器执行；当前未接入时如实保持待执行状态。",
        ],
    }
    confirmation_code = f"CONFIRM-{secrets.token_hex(4).upper()}"
    request_id = create_confirmation_request(task_id, action_kind, json.dumps(plan, ensure_ascii=False), confirmation_code)
    record_task_event(task_id, "policy", f"{permission_level} 操作必须二次确认。")
    record_task_event(task_id, "plan", json.dumps(plan, ensure_ascii=False))
    record_task_event(task_id, "awaiting_confirmation", f"确认请求 #{request_id} 已创建。")
    response = (
        "## 外部操作草稿（尚未执行）\n\n"
        f"请求：{user_request}\n\n"
        "此操作尚未调用任何外部系统。请先核对对象、内容和影响范围；若确认，请发送：\n\n"
        f"`确认 {confirmation_code}`\n\n"
        "确认码有效期为 30 分钟。确认只表示你授权后续适配器执行；当前没有已接入的执行适配器时，系统会明确保留为“已授权，等待适配器”，不会伪造成功。"
    )
    publish_event("task", "awaiting_confirmation", "warning", f"外部操作任务 #{task_id} 等待确认", response[:500], f"task:confirmation:{task_id}")
    return {
        "task_id": task_id,
        "response": response,
        "trace": {"mode": "awaiting_confirmation", "tools_used": []},
        "plan": plan["steps"],
        "confirmation_request_id": request_id,
        "confirmation_code": confirmation_code,
    }


def prepare_file_operation_task(user_request: str, action_kind: str) -> dict:
    """Require one explicit source/target pair before creating a file-operation confirmation."""
    pattern = FILE_OPERATION_PATTERNS.get(action_kind)
    match = pattern.fullmatch(user_request.strip()) if pattern else None
    if not match:
        task_id = create_task("file_operation_preview", user_request, "prepare")
        response = (
            "## 文件操作预览未创建\n\n"
            "没有可靠识别到唯一的来源和目标，因此没有生成确认码，也没有访问或修改文件。\n\n"
            "请使用以下一种格式：\n"
            "- `移动文件 C:\\资料\\报告.pdf 到 C:\\归档\\`\n"
            "- `重命名文件 C:\\资料\\旧名.pdf 为 新名.pdf`\n"
            "- `归档文件 C:\\资料\\报告.pdf 到 C:\\归档\\`"
        )
        record_task_event(task_id, "policy", "文件操作缺少唯一来源或目标；未创建外部操作确认。")
        complete_task(task_id, response)
        return {
            "task_id": task_id,
            "response": response,
            "trace": {"mode": "draft_missing_fields", "tools_used": []},
            "plan": ["补充唯一来源路径", "补充唯一目标路径", "重新生成逐项预览"],
        }
    source = match.group(1).strip().strip('"\'')
    target = match.group(2).strip().strip('"\'')
    if not source or not target or any(character in source + target for character in ("\x00", "*", "?", "\n")):
        raise ValueError("文件预览只接受单一、无通配符的来源和目标")
    result = prepare_external_action_task(user_request, "external", action_kind)
    operation = "移动/归档" if action_kind == "file_move" else "重命名"
    preview = (
        f"## 文件{operation}逐项预览（尚未执行）\n\n"
        f"- 来源：`{source}`\n"
        f"- 目标：`{target}`\n"
        "- 同名覆盖：禁止；当前未扫描磁盘，是否冲突尚未核对\n"
        "- 外部状态：未访问、未移动、未重命名\n\n"
    )
    result["response"] = preview + result["response"]
    record_task_event(
        result["task_id"],
        "file_operation_preview",
        json.dumps({"action_kind": action_kind, "source": source, "target": target, "executed": False}, ensure_ascii=False),
    )
    result["preview"] = {"source": source, "target": target, "executed": False}
    return result


def authorize_external_action_task(task_id: int, action_kind: str) -> str:
    """Authorize then delegate through the adapter boundary, with durable audit evidence."""
    execution = execute_confirmed_action(task_id, action_kind)
    evidence_json = json.dumps(execution.evidence, ensure_ascii=False)
    record_adapter_execution(task_id, execution.adapter_id, action_kind, execution.status, evidence_json)
    if execution.status == "executed":
        response = execution.summary
        complete_task(task_id, response)
        record_task_event(task_id, "adapter_executed", f"{execution.adapter_id}: {evidence_json}")
        publish_event("task", "completed", "info", f"任务 #{task_id} 已由适配器执行", response, f"task:completed:{task_id}")
        return response
    if execution.status == "not_configured":
        response = f"已收到明确授权，但尚未执行。{execution.summary}"
        mark_task_authorized_pending_adapter(task_id, response)
        record_task_event(task_id, "authorized_pending_adapter", f"{execution.adapter_id}: {evidence_json}")
        publish_event("task", "authorized_pending_adapter", "info", f"任务 #{task_id} 已授权，等待适配器", response, f"task:authorized:{task_id}")
        return response
    error = f"Adapter {execution.adapter_id} failed: {execution.summary}"
    fail_task(task_id, error)
    record_task_event(task_id, "adapter_failed", f"{execution.adapter_id}: {evidence_json}")
    publish_event("task", "failed", "warning", f"任务 #{task_id} 的适配器执行失败", error, f"task:failed:{task_id}")
    return error


def cancel_external_action_task(task_id: int, confirmation_request_id: int) -> str:
    """Cancel a not-yet-authorized external action and preserve the audit trail."""
    request = cancel_confirmation_request(confirmation_request_id)
    if request["task_id"] != task_id:
        raise ValueError("Confirmation request does not belong to this task")
    response = "外部操作草稿已取消；确认码已失效，未调用任何外部系统。"
    cancel_task(task_id, response)
    record_task_event(task_id, "cancelled", f"确认请求 #{confirmation_request_id} 已取消。")
    publish_event("task", "cancelled", "info", f"外部操作任务 #{task_id} 已取消", response, f"task:cancelled:{task_id}")
    return response


def render_specialist_result(result: SpecialistResult) -> str:
    """Render structured local analysis without hiding its limits."""
    blocks = [f"## {result.title}", result.summary]
    for heading, items in result.sections.items():
        blocks.append(f"### {heading}\n" + "\n".join(f"- {item}" for item in items))
    if result.warnings:
        blocks.append("### 使用边界\n" + "\n".join(f"- {warning}" for warning in result.warnings))
    return "\n\n".join(blocks)


def run_uploaded_document_summary_task(filename: str, content: bytes) -> dict:
    """Import an explicitly uploaded supported document, then run the document specialist."""
    task_id = create_task("document_import_summary", f"导入并摘要：{filename}", "read")
    plan = ["校验用户上传文件的名称、类型与大小", "只读提取上传内容", "生成结构化摘要并记录导入证据"]
    record_task_event(task_id, "started", "已创建用户上传文档的只读摘要任务。")
    try:
        for index, step in enumerate(plan, 1):
            record_task_event(task_id, "plan", f"{index}. {step}")
        imported = read_uploaded_document(filename, content)
        record_task_event(task_id, "adapter_read", json.dumps(imported.evidence, ensure_ascii=False))
        specialist = DocumentSummarySpecialist()
        result = specialist.execute(
            SpecialistRequest(
                goal="生成文档摘要",
                text=imported.text,
                context={"title": f"文档摘要：{imported.filename}", "source": "user_upload"},
            )
        )
        response = render_specialist_result(result)
        intelligence = analyze_document_intelligence(imported.text, imported.filename, imported.ocr_used)
        response += "\n\n---\n\n" + render_specialist_result(intelligence.result)
        record_task_event(
            task_id,
            "document_intelligence",
            json.dumps(
                {
                    "document_type": intelligence.document_type,
                    "ocr_used": imported.ocr_used,
                    "original_bytes_persisted": False,
                },
                ensure_ascii=False,
            ),
        )
        record_task_event(task_id, "verification", "已由用户上传适配器读取文件并生成摘要；未扫描本地目录。")
        record_task_event(task_id, "completed", "完成方式：user_uploaded_text_import")
        complete_task(task_id, response)
        publish_event("task", "completed", "info", f"文档导入摘要任务 #{task_id} 已完成", response[:500], f"task:completed:{task_id}")
        return {
            "task_id": task_id,
            "response": response,
            "trace": {
                "mode": "ocr_read_only" if imported.ocr_used else "read_only",
                "tools_used": ["user_uploaded_text_import", specialist.name, "document_intelligence"],
            },
            "plan": plan,
            "import_evidence": imported.evidence,
            "document_type": intelligence.document_type,
        }
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        record_task_event(task_id, "failed", error)
        fail_task(task_id, error)
        publish_event("task", "failed", "warning", f"文档导入摘要任务 #{task_id} 执行失败", error, f"task:failed:{task_id}")
        raise


def run_calendar_ics_draft_task(title: str, starts_at: datetime, ends_at: datetime, description: str = "") -> dict:
    """Prepare a browser-downloadable calendar draft without creating an external event."""
    task_id = create_task("calendar_ics_draft", f"生成日历草稿：{title}", "prepare")
    plan = ["校验标题与起止时间", "生成本地 .ics 日历草稿", "记录草稿证据；不连接或创建外部日历"]
    record_task_event(task_id, "started", "已创建本地日历草稿任务。")
    try:
        for index, step in enumerate(plan, 1):
            record_task_event(task_id, "plan", f"{index}. {step}")
        draft = create_calendar_ics_draft(title, starts_at, ends_at, description)
        record_task_event(task_id, "adapter_prepare", json.dumps(draft.evidence, ensure_ascii=False))
        response = "已生成可下载的 .ics 日历草稿；尚未导入或创建任何外部日历事件。"
        record_task_event(task_id, "verification", "已生成 RFC 5545 风格日历内容，未调用外部账户。")
        record_task_event(task_id, "completed", "完成方式：local_ics_draft")
        complete_task(task_id, response)
        publish_event("task", "completed", "info", f"日历草稿任务 #{task_id} 已完成", response, f"task:completed:{task_id}")
        return {
            "task_id": task_id,
            "response": response,
            "trace": {"mode": "draft", "tools_used": ["calendar_ics_draft"]},
            "plan": plan,
            "filename": draft.filename,
            "content": draft.content,
            "evidence": draft.evidence,
        }
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        record_task_event(task_id, "failed", error)
        fail_task(task_id, error)
        publish_event("task", "failed", "warning", f"日历草稿任务 #{task_id} 执行失败", error, f"task:failed:{task_id}")
        raise


def run_local_specialist_task(specialist: object, request: SpecialistRequest) -> dict:
    """Persist the lifecycle of one local, read-only specialist execution."""
    name = getattr(specialist, "name", "local_specialist")
    task_id = create_task(name, request.goal, "read")
    plan = ["仅处理用户本次提供的文本", f"调用 {name} 专员生成结构化分析", "记录结果与使用边界"]
    record_task_event(task_id, "started", f"已创建本地只读专员任务：{name}")
    try:
        for index, step in enumerate(plan, 1):
            record_task_event(task_id, "plan", f"{index}. {step}")
        record_task_event(task_id, "tool", name)
        result = specialist.execute(request)
        response = render_specialist_result(result)
        record_task_event(task_id, "verification", "已生成结构化结果；未调用外部账户、消息或文件系统。")
        record_task_event(task_id, "completed", "完成方式：local_read_only")
        complete_task(task_id, response)
        publish_event("task", "completed", "info", f"本地专员任务 #{task_id} 已完成", response[:500], f"task:completed:{task_id}")
        return {
            "task_id": task_id,
            "response": response,
            "trace": {"mode": result.mode, "tools_used": [name]},
            "plan": plan,
            "result": result.to_dict(),
        }
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        record_task_event(task_id, "failed", error)
        fail_task(task_id, error)
        publish_event("task", "failed", "warning", f"本地专员任务 #{task_id} 执行失败", error, f"task:failed:{task_id}")
        raise


def run_repository_comparison_task(user_request: str) -> dict:
    """Compare two public repositories without a model, preserving the same task evidence."""
    repositories = repository_names_from_text(user_request)
    if len(repositories) < 2:
        raise ValueError("请在对比请求中提供两个 owner/repository 或 GitHub 链接")
    task_id = create_task("repository_comparison", user_request, "read")
    plan = ["读取两个仓库的公开事实", "计算维护健康度", "核验并输出透明对比结论"]
    record_task_event(task_id, "started", "已创建只读项目对比任务")
    try:
        for index, step in enumerate(plan, 1):
            record_task_event(task_id, "plan", f"{index}. {step}")
        record_task_event(task_id, "tool", "compare_repositories")
        comparison = compare_repositories(repositories[0], repositories[1])
        rows = []
        for item in comparison["repositories"]:
            repository, health = item["repository"], item["health"]
            rows.append(
                f"- [{repository['full_name']}]({repository['url']})：Star {repository['stars']}，"
                f"语言 {repository['language']}，许可证 {repository['license']}，健康分 {health['score']}"
            )
        response = "## 项目对比\n\n" + "\n".join(rows) + f"\n\n**建议**：{comparison['recommendation']}"
        record_task_event(task_id, "verification", "已读取两个仓库并生成基于公开事实的对比")
        record_task_event(task_id, "completed", "完成方式：deterministic_comparison")
        complete_task(task_id, response)
        publish_event("task", "completed", "info", f"项目对比任务 #{task_id} 已完成", response[:500], f"task:completed:{task_id}")
        return {
            "task_id": task_id,
            "response": response,
            "trace": {"mode": "deterministic", "tools_used": ["compare_repositories"]},
            "plan": plan,
            "comparison": comparison,
        }
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        record_task_event(task_id, "failed", error)
        fail_task(task_id, error)
        publish_event("task", "failed", "warning", f"项目对比任务 #{task_id} 执行失败", error, f"task:failed:{task_id}")
        raise


def build_github_research_plan(user_request: str) -> list[str]:
    """Create an explicit, deterministic plan before the model begins using tools."""
    if "github.com/" in user_request:
        return [
            "读取指定仓库的公开事实、活跃度和许可证。",
            "根据用户兴趣解释用途、适配度与风险。",
            "核验回答包含仓库链接和工具依据。",
        ]
    return [
        "将自然语言目标转换为 GitHub 检索关键词。",
        "检索公开仓库，并按兴趣、活跃度和适用场景筛选。",
        "基于工具返回的事实给出结论、链接和下一步建议。",
        "核验回答已使用公开数据工具，且结果不为空。",
    ]


def _verify_research(response: str, trace: dict) -> tuple[bool, str]:
    if not response.strip():
        return False, "回答为空。"
    if not trace["tools_used"]:
        return False, "未记录任何 GitHub 工具调用。"
    return True, f"已核验非空回答，并记录 {len(trace['tools_used'])} 次工具调用。"


def run_github_research_task(user_request: str) -> dict:
    """Run a read-only research task and preserve its execution evidence."""
    explicit_follow = any(word in user_request.lower() for word in ("关注", "follow"))
    permission_level = "prepare" if explicit_follow else "read"
    decision = authorize(permission_level, explicit_follow)
    task_id = create_task("github_research", user_request, permission_level, decision.status)
    record_task_event(task_id, "policy", decision.reason)
    if not decision.allowed:
        record_task_event(task_id, "awaiting_confirmation", "任务未执行，等待用户确认。")
        return {"task_id": task_id, "response": "该操作需要你的确认后才会执行。", "trace": {"mode": "blocked", "tools_used": []}, "plan": []}
    record_task_event(task_id, "started", f"已创建 {permission_level} 权限的 GitHub 研究任务。")
    try:
        plan = build_github_research_plan(user_request)
        for index, step in enumerate(plan, 1):
            record_task_event(task_id, "plan", f"{index}. {step}")
        response = ""
        trace: dict = {"mode": "", "tools_used": []}
        last_error: Exception | None = None
        attempts = MAX_READ_ATTEMPTS if permission_level == "read" else 1
        for attempt in range(1, attempts + 1):
            record_task_event(task_id, "attempt_started", f"开始第 {attempt}/{attempts} 次执行")
            try:
                response, trace = answer_with_trace(user_request, plan, allow_follow=explicit_follow)
                if attempt > 1:
                    record_task_event(task_id, "retry_succeeded", f"第 {attempt} 次执行成功")
                break
            except Exception as exc:
                last_error = exc
                if attempt < attempts:
                    record_task_event(task_id, "retry_scheduled", f"第 {attempt} 次失败，将进行一次只读重试：{type(exc).__name__}: {exc}")
                    continue
                raise
        if last_error is not None and not response:
            raise last_error
        for tool_name in trace["tools_used"]:
            record_task_event(task_id, "tool", f"调用工具：{tool_name}")
        passed, verification = _verify_research(response, trace)
        record_task_event(task_id, "verification", verification)
        if not passed:
            raise RuntimeError(f"研究任务未通过核验：{verification}")
        record_task_event(task_id, "completed", f"完成方式：{trace['mode']}")
        complete_task(task_id, response)
        publish_event(
            "task", "completed", "info", f"研究任务 #{task_id} 已完成", response[:500], f"task:completed:{task_id}"
        )
        return {"task_id": task_id, "response": response, "trace": trace, "plan": plan}
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        record_task_event(task_id, "failed", error)
        fail_task(task_id, error)
        publish_event("task", "failed", "warning", f"研究任务 #{task_id} 执行失败", error, f"task:failed:{task_id}")
        raise
