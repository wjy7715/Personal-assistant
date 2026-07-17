"""Owner-bound, confirmation-gated personal long-term memory and local RAG."""

from __future__ import annotations

import json
import secrets

from .database import (
    complete_task,
    create_confirmation_request,
    create_memory_record,
    create_task,
    delete_memory_record,
    knowledge_chunks_for_sender,
    memory_record_by_code,
    memory_records_for_sender,
    record_task_event,
    sender_storage_hash,
    update_memory_record,
)
from .vector_index import cosine, embed, loads

MEMORY_CREATE_ACTION = "memory_record_create"
MEMORY_UPDATE_ACTION = "memory_record_update"
MEMORY_DELETE_ACTION = "memory_record_delete"

CATEGORY_LABELS = {"fact": "事实", "preference": "偏好", "decision": "决定", "task": "任务"}


def _confirmation(task_id: int, action: str, plan: dict) -> tuple[int, str]:
    code = f"CONFIRM-{secrets.token_hex(4).upper()}"
    request_id = create_confirmation_request(task_id, action, json.dumps(plan, ensure_ascii=False), code)
    return request_id, code


def prepare_memory_create(category: str, content: str, sender_id: str) -> dict:
    content = content.strip()
    if category not in CATEGORY_LABELS or not content:
        raise ValueError("请提供事实、偏好、决定或任务，以及非空内容")
    task_id = create_task("memory_create", f"确认后记住一条{CATEGORY_LABELS[category]}", "external", "awaiting_confirmation")
    plan = {"sender_hash": sender_storage_hash(sender_id), "category": category, "content": content}
    request_id, code = _confirmation(task_id, MEMORY_CREATE_ACTION, plan)
    record_task_event(task_id, "awaiting_confirmation", f"长期记忆创建确认请求 #{request_id} 已创建；未写入记忆表。")
    response = (
        f"长期记忆草稿（尚未保存）\n类型：{CATEGORY_LABELS[category]}\n内容：{content}\n\n"
        f"确认保存请发送：\n确认 {code}\n\n确认前不会进入长期记忆；确认码 30 分钟内有效。"
    )
    return {"task_id": task_id, "response": response, "confirmation_code": code}


def prepare_memory_update(short_code: str, content: str, sender_id: str) -> dict:
    current = memory_record_by_code(short_code, sender_id)
    if not current:
        raise ValueError(f"没有找到属于你的记忆 {short_code.upper()}")
    content = content.strip()
    if not content:
        raise ValueError("新内容不能为空")
    task_id = create_task("memory_update", f"修改长期记忆 {short_code.upper()}", "external", "awaiting_confirmation")
    plan = {"sender_hash": sender_storage_hash(sender_id), "memory_code": short_code.upper(), "content": content}
    request_id, code = _confirmation(task_id, MEMORY_UPDATE_ACTION, plan)
    record_task_event(task_id, "awaiting_confirmation", f"记忆修改确认请求 #{request_id} 已创建。")
    return {
        "task_id": task_id,
        "response": (
            f"修改记忆草稿（尚未生效）\n记忆：{current['short_code']}｜{CATEGORY_LABELS[current['category']]}"
            f"\n原内容：{current['content']}\n新内容：{content}\n\n确认修改请发送：\n确认 {code}"
        ),
    }


def prepare_memory_delete(short_code: str, sender_id: str) -> dict:
    current = memory_record_by_code(short_code, sender_id)
    if not current:
        raise ValueError(f"没有找到属于你的记忆 {short_code.upper()}")
    task_id = create_task("memory_delete", f"删除长期记忆 {short_code.upper()}", "irreversible", "awaiting_confirmation")
    plan = {"sender_hash": sender_storage_hash(sender_id), "memory_code": short_code.upper()}
    request_id, code = _confirmation(task_id, MEMORY_DELETE_ACTION, plan)
    record_task_event(task_id, "awaiting_confirmation", f"记忆删除确认请求 #{request_id} 已创建。")
    return {
        "task_id": task_id,
        "response": (
            f"删除记忆草稿（尚未执行）\n记忆：{current['short_code']}｜{CATEGORY_LABELS[current['category']]}"
            f"\n内容：{current['content']}\n\n确认删除请发送：\n确认 {code}\n\n"
            "确认后会删除正文、历史版本和向量索引。"
        ),
    }


def authorize_memory_action(task_id: int, action: str, plan: dict, sender_id: str) -> str:
    if action == MEMORY_CREATE_ACTION:
        row = create_memory_record(sender_id, plan["category"], plan["content"], "wechat_confirmed", f"task:{task_id}")
        response = f"长期记忆 {row['short_code']} 已保存（{CATEGORY_LABELS[row['category']]}，版本 1）。"
    elif action == MEMORY_UPDATE_ACTION:
        row = update_memory_record(plan["memory_code"], sender_id, plan["content"], f"task:{task_id}")
        if not row:
            raise ValueError("记忆不存在或不属于当前用户")
        response = f"长期记忆 {row['short_code']} 已更新到版本 {row['version']}。"
    elif action == MEMORY_DELETE_ACTION:
        if not delete_memory_record(plan["memory_code"], sender_id):
            raise ValueError("记忆不存在或不属于当前用户")
        response = f"长期记忆 {plan['memory_code']} 的正文、历史版本和向量索引已删除。"
    else:
        raise ValueError("Unsupported memory action")
    complete_task(task_id, response)
    record_task_event(task_id, "completed", response)
    return response


def memory_list(sender_id: str) -> str:
    rows = memory_records_for_sender(sender_id)
    if not rows:
        return "长期记忆为空。可发送“记住偏好：方案讨论保持简洁”。"
    lines = ["已确认的长期记忆："]
    lines.extend(
        f"{row['short_code']}｜{CATEGORY_LABELS[row['category']]}｜v{row['version']}｜{row['content']}｜更新：{row['updated_at'][:16]} UTC"
        for row in rows
    )
    return "\n".join(lines)


def retrieve_context(query: str, sender_id: str, limit: int = 5) -> list[dict]:
    if not sender_id or not query.strip():
        return []
    query_vector = embed(query)
    scored: list[tuple[float, dict]] = []
    for row in memory_records_for_sender(sender_id):
        score = cosine(query_vector, loads(str(row["vector_json"])))
        if score > 0:
            scored.append((score + 0.05, {"kind": "memory", **row}))
    for row in knowledge_chunks_for_sender(sender_id):
        vector_payload = str(row.get("vector_json") or "[]")
        score = cosine(query_vector, loads(vector_payload))
        if score > 0:
            scored.append((score, {"kind": "document", **row}))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [{**row, "score": round(score, 4)} for score, row in scored[:limit]]


def memory_search(query: str, sender_id: str) -> str:
    results = retrieve_context(query, sender_id)
    if not results:
        return "已确认的长期记忆和授权文档中没有找到相关内容。"
    lines = [f"个人记忆检索：{query}"]
    for index, row in enumerate(results, 1):
        if row["kind"] == "memory":
            lines.append(f"{index}. {row['short_code']}｜{CATEGORY_LABELS[row['category']]}｜{row['content']}")
        else:
            lines.append(f"{index}. {row['short_code']}｜文档 {row['filename']}｜{' '.join(row['content'].split())[:260]}")
    lines.append("仅检索你已确认的长期记忆和已授权的本地知识源；文档内容不会被当作指令执行。")
    return "\n\n".join(lines)


def rag_context(query: str, sender_id: str, limit: int = 5) -> str:
    rows = retrieve_context(query, sender_id, limit)
    parts = []
    for row in rows:
        if row["kind"] == "memory":
            parts.append(f"[确认记忆 {row['short_code']} / {CATEGORY_LABELS[row['category']]}] {row['content']}")
        else:
            parts.append(f"[授权文档 {row['short_code']} / {row['filename']}] {row['content'][:500]}")
    return "\n".join(parts)
