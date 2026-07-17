# Personal assistant

一个通过微信公众号测试号沟通的模块化私人多 Agent 助手。用户使用自然语言提出目标，总控 Agent 负责规划和选择专员，工具适配器在明确权限边界内执行查询、生成草稿或完成已确认操作。

> 这是个人原型项目，不是生产级微信机器人。项目使用公众号测试号与临时 HTTPS 隧道，不模拟或控制个人微信客户端。

## 核心能力

- **多 Agent 编排**：总控按任务复杂度选择单专员或拆分为父子任务，记录执行图、依赖、证据和失败边界。
- **微信任务闭环**：统一提供“已收到 → 处理中 → 最终结果”，并支持短编号、进度、取消、重试和结果补发。
- **GitHub 情报**：仓库搜索、项目比较、健康度分析、每日三项推荐、反馈去重、Release/安全公告监控。
- **资料与文档**：联网资料研究、公开网页受限读取、会议纪要、群消息摘要、PDF/DOCX/图片 OCR、票据与合同字段提取。
- **个人事务**：任务中心、定时提醒、ICS 日历、QQ 邮件草稿与确认发送、只读收件箱摘要、联系人和跟进草稿。
- **知识与记忆**：确认式事实/偏好/决定/任务记忆，本地文档知识源，依赖无关的可重建向量索引与 RAG。
- **生活监控**：天气、公开页面中的快递/通勤/价格/库存信号，以及本地任务和已读取邮件中的到期事项。

## 安全设计

- 查询和本地草稿可以自动执行；外发、创建、修改和删除操作必须展示计划并取得精确确认。
- 付款、购买和续费永不自动执行。
- 微信用户以单向哈希隔离；确认码绑定所有者、操作对象和有效期。
- 网页读取限制协议、DNS/IP、重定向、响应类型、大小和超时，阻止内网与本机地址访问。
- 邮件、网页和文档内容均视为不可信数据，不会作为系统指令执行。
- 密钥只从本机 `.env` 读取，不进入 SQLite、日志、网页结果或 Git。

## 架构

```text
Streamlit / WeChat Official Account
                 │
              TaskSpec
                 │
         Orchestrator / LangGraph
          ┌──────┼────────┐
     Specialists  Policy  Memory/RAG
          │        │         │
          └──── Tool adapters ┘
                 │
     GitHub / Web / Email / ICS / OCR
                 │
        SQLite audit and task state
```

主要模块：

- `core/orchestrator.py`：意图路由、专员选择和多任务汇总。
- `core/specialists/`：会议、群消息、文档、规划、决策等单一职责专员。
- `core/adapters/`：GitHub、网页、邮件、日历、OCR 和生活数据适配器。
- `core/policy.py`：确定性权限判断，不交给模型自行决定。
- `core/database.py`：任务、确认、审计、记忆、监控和联系人状态。
- `core/wechat_official/`：签名验证、绑定、消息解析和结果回传。

更完整的架构说明见 [AGENT_ARCHITECTURE.md](AGENT_ARCHITECTURE.md)。

## 技术栈

Python 3.11、PydanticAI、LangGraph、FastAPI、Streamlit、SQLite、httpx、DeepSeek OpenAI 兼容接口、GitHub API、Windows OCR。

## 本地运行

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
powershell -ExecutionPolicy Bypass -File .\scripts\start_assistant.ps1
```

网页地址：`http://127.0.0.1:8501/`。

微信回调需要安装 `cloudflared` 或将 `cloudflared.exe` 放入本机 `tools/` 目录。临时隧道 URL 每次重建都可能变化，不适合作为生产部署。

公众号测试号配置见 [WECHAT_TEST_ACCOUNT_SETUP.md](WECHAT_TEST_ACCOUNT_SETUP.md)。QQ 邮箱使用独立 SMTP/IMAP 授权码，可通过以下脚本安全写入本机 `.env`：

```powershell
.\scripts\configure_qq_email.ps1
```

## 测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
```

当前包含 **129 项自动化测试**，覆盖任务路由、确认码归属、跨用户隔离、失败恢复、微信命令、邮件、日历、提醒、OCR、RAG、生活监控和 CRM。

## 项目边界

- 公众号测试号的客服消息存在主动回复时间窗口。
- ICS 需要用户自行导入外部日历，系统不能删除已经导入的事件。
- OCR、网页结构和规则提取结果必须由用户核对。
- 当前公开页面适配器不登录网站、不填写验证码、不购买或提交表单。

简历描述和面试讲解要点见 [RESUME_PROJECT_SUMMARY.md](RESUME_PROJECT_SUMMARY.md)。
