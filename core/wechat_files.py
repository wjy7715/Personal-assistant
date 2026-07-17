"""One-time, in-WeChat document upload sessions for official-account users."""

from __future__ import annotations

import hashlib
import html
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from .database import create_wechat_upload_session, wechat_upload_session_by_code
from .service_health import latest_service_snapshot

MAX_WECHAT_UPLOAD_BYTES = 5_000_000
SUPPORTED_LABEL = "TXT、MD、CSV、LOG、PDF、DOCX、PNG、JPG、BMP、TIFF、WEBP"


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_upload_link(sender_id: str, purpose: str = "summary") -> dict:
    snapshot = latest_service_snapshot()
    base_url = str((snapshot.get("tunnel") or {}).get("current_url") or "").rstrip("/")
    if not base_url:
        raise RuntimeError("临时公网地址尚未就绪，请先检查服务状态。")
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(minutes=10)
    session = create_wechat_upload_session(sender_id, _token_hash(token), expires.isoformat(), purpose)
    return {
        "session": session,
        "url": f"{base_url}/wechat/upload/{quote(token, safe='')}",
        "expires_at": expires,
    }


def upload_session_status(short_code: str, sender_id: str) -> str:
    session = wechat_upload_session_by_code(short_code, sender_id)
    if not session:
        return f"没有找到文件任务 {short_code.upper()}。"
    processing_label = "正在建立知识源" if session.get("purpose") == "knowledge" else "正在总结"
    labels = {"pending": "等待上传", "processing": processing_label, "completed": "已完成", "failed": "失败", "expired": "链接已过期"}
    response = f"文件任务 {session['short_code']}\n状态：{labels.get(session['status'], session['status'])}"
    if session["filename"]:
        response += f"\n文件：{session['filename']}"
    if session["task_id"]:
        response += f"\n内部任务：#{session['task_id']}"
    if session.get("delivery_status") == "failed":
        response += "\n摘要已保存，但微信推送失败；可发送“结果 内部任务编号”补发。"
    if session["status"] == "failed":
        response += "\n处理失败，请发送“上传文件”获取新链接后重新选择文件。"
    return response


def render_upload_page(token: str) -> str:
    safe_token = html.escape(token, quote=True)
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>私人助手文档总结</title>
<style>body{{font-family:system-ui;margin:2rem;max-width:40rem}}button,input{{font-size:1rem;margin:.7rem 0}}#status{{white-space:pre-wrap}}</style></head>
<body><h2>上传文档并总结</h2><p>支持 {SUPPORTED_LABEL}，最大 5 MB。原文件仅在内存中处理，不写入本地磁盘。</p>
<input id="file" type="file" accept=".txt,.md,.csv,.log,.pdf,.docx,.png,.jpg,.jpeg,.bmp,.tif,.tiff,.webp"><br><button id="send">开始上传</button>
<p id="status">请选择文件。</p><script>
document.getElementById('send').onclick=async()=>{{const f=document.getElementById('file').files[0];const s=document.getElementById('status');
if(!f){{s.textContent='请先选择文件。';return}};if(f.size>5000000){{s.textContent='文件超过 5 MB。';return}};
s.textContent='正在上传…';try{{const r=await fetch('/wechat/upload/{safe_token}',{{method:'POST',headers:{{'Content-Type':'application/octet-stream','X-Filename':encodeURIComponent(f.name)}},body:f}});s.textContent=await r.text()}}catch(e){{s.textContent='上传失败，请返回微信重新获取链接。'}}}};
</script></body></html>"""


def hash_upload_token(token: str) -> str:
    return _token_hash(token)
