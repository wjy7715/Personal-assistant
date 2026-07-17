"""Restricted browser specialist for public reads and non-submitting form drafts."""

from __future__ import annotations

import json
import re
from urllib.parse import urlparse

from .adapters.public_page import PublicPage, PublicPageUnavailable, read_public_page
from .database import complete_task, create_task, fail_task, publish_event, record_task_event


URL_PATTERN = re.compile(r"https?://[^\s<>\"'，。]+", re.IGNORECASE)
ASSIGNMENT_PATTERN = re.compile(r"^\s*([^：:\n]{1,80})\s*[：:]\s*(.+?)\s*$", re.MULTILINE)
FORM_DRAFT_SIGNALS = ("填写表单", "填表", "表单草稿", "表单预览")
SENSITIVE_FIELD_SIGNALS = (
    "password", "passwd", "pwd", "密码", "验证码", "otp", "token", "secret",
    "card", "银行卡", "信用卡", "cvv", "cvc", "身份证", "idcard",
)


def extract_public_url(request: str) -> str:
    match = URL_PATTERN.search(request)
    if not match:
        raise ValueError("请提供一个完整的公开 HTTP/HTTPS 网页地址。")
    return match.group(0).rstrip(")]}")


def is_form_draft_request(request: str) -> bool:
    normalized = request.casefold()
    return any(signal in normalized for signal in FORM_DRAFT_SIGNALS)


def _page_evidence(page: PublicPage) -> dict[str, object]:
    return {
        "requested_url": page.requested_url,
        "final_url": page.final_url,
        "title": page.title,
        "content_type": page.content_type,
        "text_characters": len(page.text),
        "link_count": len(page.links),
        "form_count": len(page.forms),
        "network_method": "GET",
        "cookies_used": False,
        "external_state_changed": False,
    }


def _task_failure(task_id: int, exc: Exception) -> None:
    error = f"{type(exc).__name__}: {exc}"
    record_task_event(task_id, "failed", error)
    fail_task(task_id, error)
    publish_event("task", "failed", "warning", f"浏览器专员任务 #{task_id} 失败", error, f"task:failed:{task_id}")


def _read_with_one_retry(task_id: int, url: str) -> PublicPage:
    """Retry one bounded read and keep both attempts visible in the audit log."""
    last_error: Exception | None = None
    for attempt in range(1, 3):
        record_task_event(task_id, "attempt_started", f"公开网页读取尝试 {attempt}/2。")
        try:
            page = read_public_page(url)
            if attempt > 1:
                record_task_event(task_id, "retry_succeeded", "第二次受限 GET 读取成功。")
            return page
        except (PublicPageUnavailable, OSError) as exc:
            last_error = exc
            if attempt == 1:
                record_task_event(task_id, "retry_scheduled", f"首次读取失败，将重试一次：{type(exc).__name__}: {exc}")
    assert last_error is not None
    raise last_error


def run_public_page_task(request: str) -> dict:
    """Read one explicitly supplied public URL without browser session state."""
    url = extract_public_url(request)
    task_id = create_task("browser_public_read", f"读取公开网页：{url}", "read")
    plan = ["校验网址和公网解析结果", "使用无登录 GET 读取受限页面", "保存来源与结构化只读证据"]
    record_task_event(task_id, "started", "已创建受限公开网页读取任务。")
    try:
        for index, step in enumerate(plan, 1):
            record_task_event(task_id, "plan", f"{index}. {step}")
        page = _read_with_one_retry(task_id, url)
        evidence = _page_evidence(page)
        record_task_event(task_id, "browser_evidence", json.dumps(evidence, ensure_ascii=False))
        excerpt = page.text[:2000].strip()
        links = "\n".join(
            f"- [{item.text or urlparse(item.url).netloc}]({item.url})" for item in page.links[:8]
        ) or "- 未提取到公开 HTTP/HTTPS 链接"
        response = (
            "## 公开网页读取结果\n\n"
            f"- 标题：{page.title or '未提供'}\n"
            f"- 最终来源：{page.final_url}\n"
            f"- 内容类型：{page.content_type}\n"
            f"- 识别到表单：{len(page.forms)} 个\n\n"
            "### 正文摘录（外部不可信内容）\n\n"
            f"{excerpt}\n\n"
            "### 页面链接\n\n"
            f"{links}\n\n"
            "### 安全边界\n\n"
            "仅执行一次受限 GET；没有登录、点击、填写、提交、下载文件或保存 Cookie。"
        )
        record_task_event(task_id, "verification", "已保存最终 URL、页面标题、内容类型、链接与表单数量；外部状态未改变。")
        complete_task(task_id, response)
        publish_event("task", "completed", "info", f"浏览器读取任务 #{task_id} 已完成", response[:500], f"task:completed:{task_id}")
        return {
            "task_id": task_id,
            "response": response,
            "trace": {"mode": "restricted_public_read", "tools_used": ["public_page_reader"]},
            "plan": plan,
            "evidence": evidence,
        }
    except Exception as exc:
        _task_failure(task_id, exc)
        raise


def _assignments(request: str) -> dict[str, str]:
    assignments: dict[str, str] = {}
    for match in ASSIGNMENT_PATTERN.finditer(request):
        key = " ".join(match.group(1).split()).casefold()
        value = match.group(2).strip()
        if "http://" in key or "https://" in key:
            continue
        assignments[key] = value
    return assignments


def _is_sensitive(name: str, field_type: str = "") -> bool:
    haystack = f"{name} {field_type}".casefold()
    return field_type.casefold() == "password" or any(signal in haystack for signal in SENSITIVE_FIELD_SIGNALS)


def prepare_public_form_draft(request: str) -> dict:
    """Inspect a public form and create a masked mapping preview; never submit it."""
    url = extract_public_url(request)
    task_id = create_task("browser_form_draft", f"公开网页表单草稿：{url}", "prepare")
    plan = ["只读读取公开表单结构", "匹配用户提供的非敏感字段", "生成脱敏预览并列出缺失项；不提交"]
    record_task_event(task_id, "started", "已创建公开网页表单草稿任务；不会提交表单。")
    try:
        for index, step in enumerate(plan, 1):
            record_task_event(task_id, "plan", f"{index}. {step}")
        page = _read_with_one_retry(task_id, url)
        if not page.forms:
            raise ValueError("页面中没有识别到可检查的 HTML 表单。")
        form = page.forms[0]
        supplied = _assignments(request)
        matched: list[str] = []
        missing: list[str] = []
        refused: list[str] = []
        known_names = {field.name.casefold() for field in form.fields if field.name}
        for field in form.fields:
            name = field.name or "（未命名字段）"
            key = field.name.casefold()
            if _is_sensitive(name, field.field_type):
                if key in supplied:
                    refused.append(name)
                continue
            if key and key in supplied:
                matched.append(f"- {name}（{field.field_type}）：已提供，值未持久化")
            elif field.required:
                missing.append(name)
        for key in supplied:
            if _is_sensitive(key) and key not in known_names:
                refused.append(key)
        evidence = {
            **_page_evidence(page),
            "form_action": form.action,
            "form_method": form.method,
            "field_count": len(form.fields),
            "matched_field_count": len(matched),
            "missing_required_count": len(missing),
            "refused_sensitive_count": len(set(refused)),
            "submitted": False,
            "values_persisted": False,
        }
        record_task_event(task_id, "browser_evidence", json.dumps(evidence, ensure_ascii=False))
        field_schema = "\n".join(
            f"- {field.name or '（未命名）'}｜类型：{field.field_type}｜必填：{'是' if field.required else '否'}"
            for field in form.fields[:40]
        )
        response = (
            "## 表单填写草稿（尚未填写或提交）\n\n"
            f"- 页面：{page.title or page.final_url}\n"
            f"- 表单目标：{form.action}\n"
            f"- 方法：{form.method}\n\n"
            "### 字段结构\n\n"
            f"{field_schema or '- 未识别到字段'}\n\n"
            "### 非敏感字段映射\n\n"
            f"{chr(10).join(matched) if matched else '- 尚无可安全映射的已提供字段'}\n\n"
            f"- 缺少的必填字段：{', '.join(missing) if missing else '无'}\n"
            f"- 拒绝接收的敏感字段：{', '.join(sorted(set(refused))) if refused else '无'}\n\n"
            "### 安全边界\n\n"
            "本草稿只分析 HTML 结构；没有把值写入网页，没有提交、登录、保存 Cookie 或持久化字段值。密码、验证码、令牌、证件及支付字段不会进入草稿。"
        )
        record_task_event(task_id, "verification", "已生成脱敏表单映射；仅 GET，未写入页面或提交。")
        complete_task(task_id, response)
        publish_event("task", "completed", "info", f"表单草稿任务 #{task_id} 已完成", response[:500], f"task:completed:{task_id}")
        return {
            "task_id": task_id,
            "response": response,
            "trace": {"mode": "form_draft", "tools_used": ["public_page_reader", "form_schema_parser"]},
            "plan": plan,
            "evidence": evidence,
        }
    except Exception as exc:
        _task_failure(task_id, exc)
        raise
