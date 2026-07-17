"""ASGI application for the WeChat Official Account test callback."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
from typing import Callable
from urllib.parse import unquote

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response

from ..database import (
    complete_wechat_job,
    fail_wechat_job,
    finalize_wechat_job_cancellation,
    mark_wechat_job_running,
    record_channel_audit,
    record_task_event,
    set_wechat_job_delivery,
    wechat_job_by_code,
    claim_wechat_upload_session,
    complete_wechat_upload_session,
    fail_wechat_upload_session,
    set_wechat_upload_delivery,
    calendar_download_available,
    claim_calendar_download,
)
from ..tasks import run_uploaded_document_summary_task
from ..knowledge_service import run_uploaded_knowledge_import_task
from ..wechat_files import MAX_WECHAT_UPLOAD_BYTES, hash_upload_token, render_upload_page
from .config import WeChatOfficialSettings
from .outbound import WeChatCustomerServiceNotifier
from .service import CHANNEL, InboundResult, handle_inbound_text, inbound_message_key, run_personal_task, sender_fingerprint
from .signature import verify_signature
from .xml_messages import parse_text_message, render_text_reply


def create_app(
    settings: WeChatOfficialSettings | None = None,
    task_runner: Callable[..., dict] | None = None,
    notifier: WeChatCustomerServiceNotifier | None = None,
) -> FastAPI:
    current_settings = settings or WeChatOfficialSettings.from_environment()
    current_notifier = notifier or WeChatCustomerServiceNotifier(current_settings)
    app = FastAPI(title="Personal Assistant WeChat Test Callback", docs_url=None, redoc_url=None)

    @app.get("/healthz")
    async def healthz() -> dict[str, object]:
        return {
            "status": "ready" if current_settings.configured else "configuration_required",
            "test_mode": current_settings.test_mode,
            "auto_reply_enabled": current_settings.auto_reply_enabled,
            "active_push_configured": current_notifier.available,
        }

    async def deliver_result(completed: InboundResult, open_id: str, update_job_delivery: bool = True) -> str:
        try:
            if completed.reply and current_notifier.available:
                delivered = await asyncio.to_thread(current_notifier.send_text, open_id, completed.reply)
                outcome = "delivered" if delivered else "not_configured"
                record_channel_audit(CHANNEL, sender_fingerprint(open_id), "outbound", outcome, completed.task_id)
                if completed.task_id:
                    record_task_event(completed.task_id, "wechat_delivery", outcome)
                if completed.job_code and update_job_delivery:
                    set_wechat_job_delivery(completed.job_code, outcome)
                return outcome
        except Exception as exc:
            record_channel_audit(CHANNEL, sender_fingerprint(open_id), "outbound", f"failed:{type(exc).__name__}")
            if completed.task_id:
                record_task_event(completed.task_id, "wechat_delivery", f"failed:{type(exc).__name__}")
            if completed.job_code and update_job_delivery:
                set_wechat_job_delivery(completed.job_code, "failed")
            return "failed"
        return "not_configured"

    async def deliver_when_ready(work: asyncio.Task[InboundResult], open_id: str) -> None:
        completed = await work
        await deliver_result(completed, open_id)

    async def run_deferred_job(seed: InboundResult, open_id: str, runner: Callable[..., dict]) -> None:
        code = seed.job_code
        # The acknowledgement is a passive callback reply while progress is an
        # active message.  Leave enough time for WeChat to display the callback
        # reply first; active progress/final messages remain sequential here.
        await asyncio.sleep(1.2)
        if not code or not mark_wechat_job_running(code):
            return
        await deliver_result(
            InboundResult(f"任务 {code} 正在处理中。可发送“进度 {code}”查看状态。", job_code=code),
            open_id,
            update_job_delivery=False,
        )
        try:
            kwargs = {"entrypoint": CHANNEL}
            if "sender_id" in inspect.signature(runner).parameters:
                kwargs["sender_id"] = open_id
            task = await asyncio.to_thread(runner, seed.deferred_request, **kwargs)
            task_id = task.get("task_id")
            job = wechat_job_by_code(code, open_id)
            if job and job["status"] == "cancellation_requested":
                finalize_wechat_job_cancellation(code)
                await deliver_result(
                    InboundResult(
                        f"任务 {code} 已停止后续结果推送。当前步骤可能已经执行完成，但系统没有把它伪装成强制终止。",
                        task_id,
                        job_code=code,
                    ),
                    open_id,
                )
                return
            complete_wechat_job(code, int(task_id) if task_id is not None else None)
            response = str(task.get("response") or "任务已完成，结果已保存在网页任务中心。")
            await deliver_result(
                InboundResult(f"任务 {code} 已完成。\n\n{response}", task_id, job_code=code),
                open_id,
            )
        except Exception as exc:
            fail_wechat_job(code, f"{type(exc).__name__}: {exc}")
            await deliver_result(
                InboundResult(
                    f"任务 {code} 处理失败，未伪造执行结果。失败记录已保存；可发送“重试 {code}”。",
                    job_code=code,
                ),
                open_id,
            )

    async def process_uploaded_document(session: dict, filename: str, content: bytes) -> None:
        task_id = None
        try:
            if session.get("purpose") == "knowledge":
                result = await asyncio.to_thread(
                    run_uploaded_knowledge_import_task,
                    filename,
                    content,
                    str(session["sender_hash"]),
                )
            else:
                result = await asyncio.to_thread(run_uploaded_document_summary_task, filename, content)
            task_id = int(result["task_id"])
            complete_wechat_upload_session(int(session["id"]), task_id)
            open_id = await asyncio.to_thread(current_notifier.authorized_open_id)
            if not open_id or hashlib.sha256(open_id.encode("utf-8")).hexdigest() != session["sender_hash"]:
                raise RuntimeError("无法解析已绑定的文件任务接收者")
            delivery = await deliver_result(
                InboundResult(
                    f"文件任务 {session['short_code']} 已完成。\n\n{result['response']}",
                    task_id,
                ),
                open_id,
            )
            set_wechat_upload_delivery(int(session["id"]), delivery)
        except Exception as exc:
            if task_id is None:
                fail_wechat_upload_session(int(session["id"]), f"{type(exc).__name__}: {exc}")
            else:
                set_wechat_upload_delivery(int(session["id"]), "failed", f"{type(exc).__name__}: {exc}")
            try:
                open_id = await asyncio.to_thread(current_notifier.authorized_open_id)
                if open_id and hashlib.sha256(open_id.encode("utf-8")).hexdigest() == session["sender_hash"]:
                    await deliver_result(
                        InboundResult(
                            f"文件任务 {session['short_code']} 处理失败，未伪造摘要。请发送“上传文件”获取新链接后重试。",
                            task_id,
                        ),
                        open_id,
                    )
            except Exception:
                pass

    @app.get("/wechat/upload/{token}")
    async def upload_page(token: str) -> HTMLResponse:
        if len(token) < 20 or len(token) > 100:
            return HTMLResponse("链接无效。", status_code=404)
        return HTMLResponse(render_upload_page(token), headers={"Cache-Control": "no-store"})

    @app.post("/wechat/upload/{token}")
    async def receive_upload(token: str, request: Request) -> PlainTextResponse:
        encoded_name = request.headers.get("x-filename", "")
        filename = unquote(encoded_name).strip()
        if not filename or len(filename) > 255 or any(character in filename for character in ("/", "\\", "\x00")):
            return PlainTextResponse("文件名无效。", status_code=400)
        declared_size = request.headers.get("content-length")
        if declared_size and (not declared_size.isdigit() or int(declared_size) > MAX_WECHAT_UPLOAD_BYTES):
            return PlainTextResponse("文件超过 5 MB。", status_code=413)
        chunks: list[bytes] = []
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_WECHAT_UPLOAD_BYTES:
                return PlainTextResponse("文件超过 5 MB。", status_code=413)
            chunks.append(chunk)
        if not size:
            return PlainTextResponse("文件为空。", status_code=400)
        session = claim_wechat_upload_session(hash_upload_token(token), filename)
        if not session:
            return PlainTextResponse("链接无效、已过期或已经使用，请返回微信重新获取。", status_code=410)
        asyncio.create_task(process_uploaded_document(session, filename, b"".join(chunks)))
        activity = "建立本地知识源" if session.get("purpose") == "knowledge" else "总结"
        return PlainTextResponse(f"文件任务 {session['short_code']} 已收到，正在{activity}；完成后会通过微信发送结果。")

    @app.get("/wechat/calendar/{token}")
    async def calendar_download_page(token: str) -> HTMLResponse:
        if len(token) < 20 or len(token) > 100:
            return HTMLResponse("日历下载链接无效。", status_code=404)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        if not calendar_download_available(token_hash):
            return HTMLResponse("日历下载链接无效、已过期或已经使用。", status_code=410)
        page = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>下载日历文件</title></head><body style="font-family:system-ui;max-width:560px;margin:48px auto;padding:0 20px"><h1>下载日历文件</h1><p>点击按钮后会生成一次下载；文件需由你自行导入日历应用。</p><form method="post"><button type="submit" style="font-size:18px;padding:12px 20px">下载 .ics 文件</button></form><p style="color:#666">此页面不会连接或写入你的日历账户。</p></body></html>"""
        return HTMLResponse(page, headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow"})

    @app.post("/wechat/calendar/{token}")
    async def download_calendar(token: str) -> Response:
        if len(token) < 20 or len(token) > 100:
            return PlainTextResponse("日历下载链接无效。", status_code=404)
        event = claim_calendar_download(hashlib.sha256(token.encode("utf-8")).hexdigest())
        if not event or not event.get("ics_content"):
            return PlainTextResponse("日历下载链接无效、已过期或已经使用。", status_code=410)
        filename = f"calendar-{event['short_code']}.ics"
        return Response(
            bytes(event["ics_content"]),
            media_type="text/calendar; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
        )
    @app.get("/wechat/official/callback")
    async def verify_callback(signature: str = "", timestamp: str = "", nonce: str = "", echostr: str = "") -> PlainTextResponse:
        if not current_settings.configured or not verify_signature(current_settings.token, signature, timestamp, nonce):
            return PlainTextResponse("forbidden", status_code=403)
        return PlainTextResponse(echostr)

    @app.post("/wechat/official/callback")
    async def receive_callback(request: Request, signature: str = "", timestamp: str = "", nonce: str = "") -> PlainTextResponse:
        if not current_settings.configured or not verify_signature(current_settings.token, signature, timestamp, nonce):
            return PlainTextResponse("forbidden", status_code=403)
        if not current_settings.test_mode:
            return PlainTextResponse("test_mode_required", status_code=503)
        try:
            message = parse_text_message(await request.body())
        except ValueError:
            return PlainTextResponse("success")
        if message is None:
            return PlainTextResponse("success")

        runner = task_runner or run_personal_task
        work = asyncio.create_task(
            asyncio.to_thread(
                handle_inbound_text,
                current_settings,
                message.from_user,
                message.content,
                runner,
                inbound_message_key(message.from_user, message.message_id, message.created_at, message.content),
                current_notifier.available,
            )
        )
        try:
            result: InboundResult = await asyncio.wait_for(
                asyncio.shield(work),
                timeout=current_settings.task_timeout_seconds,
            )
        except TimeoutError:
            if current_notifier.available:
                asyncio.create_task(deliver_when_ready(work, message.from_user))
                result = InboundResult("已收到，正在查询；完成后会通过微信发送结果。")
            else:
                result = InboundResult("已收到请求，仍在处理；请稍后到网页任务中心查看结果。")
        if result.deferred_request and result.job_code:
            asyncio.create_task(run_deferred_job(result, message.from_user, runner))
        if result.active_delivery:
            if current_notifier.available:
                asyncio.create_task(deliver_result(result, message.from_user))
                label = result.job_code or (f"#{result.task_id}" if result.task_id is not None else "当前查询")
                result = InboundResult(
                    f"正在通过微信分段发送任务 {label} 的完整结果。",
                    result.task_id,
                    job_code=result.job_code,
                )
            else:
                result = InboundResult("主动推送尚未配置，无法在微信中补发；结果仍保存在网页任务历史。", result.task_id)
        if result.reply is None:
            return PlainTextResponse("success")
        return PlainTextResponse(render_text_reply(message.from_user, message.to_user, result.reply), media_type="application/xml")

    return app


app = create_app()
