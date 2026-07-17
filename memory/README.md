# 项目本地便携记忆文件夹

跨项目的个人偏好现在位于 `C:\Users\Administrator\.codex\personal-memory\PROFILE.md`，由用户级 `C:\Users\Administrator\.codex\AGENTS.md` 引导 Codex 在新项目中读取。

本文件夹只保存当前“个人 Agent”项目的可迁移上下文。

这个文件夹用于迁移助手的重要长期记忆，不包含 API Key、`.env`、完整任务结果或运行日志。

## 包含内容

- `assistant_memory.json`：兴趣画像、协作偏好、推荐反馈和关注仓库的可导入快照。
- `PROJECT_CONTEXT.md`：最终目标、权限边界和当前技术路线的摘要。

## 迁移到新电脑

1. 复制整个项目，至少复制此 `memory` 文件夹及项目文档。
2. 安装依赖并创建 `.env`，但**不要复制旧 API Key**；请在新电脑创建或填写自己的 Key。
3. 在项目根目录运行：

   ```powershell
   .\.venv\Scripts\python.exe scripts\import_memory.py
   ```

4. 启动网页。兴趣、协作偏好和关注仓库会恢复到新的本地 SQLite 数据库。

## 手动导出

每次每日自动任务后会刷新 `assistant_memory.json`。你也可以随时运行：

```powershell
.\.venv\Scripts\python.exe scripts\export_memory.py
```

请把这个文件夹当作私人数据保管；若使用 Git，请不要将包含个人偏好的快照推送到公开仓库。
