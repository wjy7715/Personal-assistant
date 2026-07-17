from __future__ import annotations

import httpx

from .config import DEEPSEEK_API_KEY
from .database import feedback_summary, get_interests, get_user_memory
from .github import health_assessment, repository_details, search_repositories
from .github_tools import follow_github_repository, inspect_github_repository, search_github_repositories


SYSTEM_PROMPT = """你是个人 GitHub 研究员 Agent。使用工具获取事实后，用简洁中文回答。
用户关注 AI Agent、Python、自动化、个人效率、前后端和后端。不要编造仓库数据；给出链接、适用场景、风险和下一步建议。"""

def answer(message: str) -> str:
    """Compatibility entrypoint for callers that only need text."""
    return answer_with_trace(message)[0]


def answer_with_trace(message: str, plan: list[str] | None = None, allow_follow: bool = False) -> tuple[str, dict]:
    """Return answer text plus truthful execution metadata for the task ledger."""
    if not DEEPSEEK_API_KEY:
        tools = ["github_repository"] if "github.com/" in message else ["github_search"]
        return fallback_answer(message), {"mode": "fallback", "tools_used": tools}
    try:
        from pydantic_ai import Agent
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider

        model = OpenAIChatModel("deepseek-chat", provider=OpenAIProvider(base_url="https://api.deepseek.com", api_key=DEEPSEEK_API_KEY))
        agent = Agent(
            model,
            system_prompt=(
                f"{SYSTEM_PROMPT}\n当前兴趣：{get_interests()}\n反馈摘要：{feedback_summary()}"
                f"\n用户协作偏好：{get_user_memory('collaboration_preferences')[:1200]}"
                f"\n本次执行计划：{'；'.join(plan or [])}"
            ),
        )
        tools_used: list[str] = []

        @agent.tool_plain
        def github_search(query: str) -> str:
            """搜索 GitHub 公开仓库。query 使用英文关键词和 GitHub 搜索限定语。"""
            tools_used.append("github_search")
            return search_github_repositories(query)

        @agent.tool_plain
        def github_repository(full_name: str) -> str:
            """读取一个仓库详情并计算健康度，full_name 格式为 owner/repository。"""
            tools_used.append("github_repository")
            return inspect_github_repository(full_name)

        if allow_follow:
            @agent.tool_plain
            def follow_repository(full_name: str, note: str = "") -> str:
                """把仓库加入用户关注列表，仅在用户明确要求关注时调用。"""
                tools_used.append("follow_repository")
                return follow_github_repository(full_name, note)

        return agent.run_sync(message).output, {"mode": "agent", "tools_used": tools_used}
    except Exception as exc:
        tools = ["github_repository"] if "github.com/" in message else ["github_search"]
        return (
            fallback_answer(message, f"模型暂不可用（{type(exc).__name__}），已切换到 GitHub 数据模式。"),
            {"mode": "fallback", "tools_used": tools},
        )


def fallback_answer(message: str, prefix: str = "") -> str:
    """无模型密钥时仍让项目可测试；这是降级模式，不模拟 Agent 推理。"""
    try:
        if "github.com/" in message:
            full_name = message.split("github.com/", 1)[1].strip().strip("/").split()[0].split("?")[0]
            repo = repository_details(full_name)
            health = health_assessment(repo)
            return f"{prefix}\n\n## {repo['full_name']}\n{repo['description']}\n\n- 健康度：**{health['level']}**（{health['score']}/100）\n- {health['reason']}\n- 技术栈：{repo['language']}；主题：{', '.join(repo['topics']) or '未标注'}\n- 链接：{repo['url']}"
        query = message.replace("搜索", "").replace("推荐", "").strip() or get_interests()
        # 降级模式没有模型来做二次筛选，先避开大量刚创建的零 Star 噪声仓库。
        if "stars:" not in query:
            query = f"{query} stars:>50"
        repos = search_repositories(query)
        lines = [f"{prefix}\n\n当前处于 GitHub 数据模式。搜索：**{query}**"]
        for index, repo in enumerate(repos[:5], 1):
            health = health_assessment(repo)
            lines.append(f"{index}. [{repo['full_name']}]({repo['url']}) — {repo['description']}\n   Star {repo['stars']} · {repo['language']} · {health['level']}")
        return "\n\n".join(lines)
    except httpx.HTTPError as exc:
        return f"GitHub 请求失败：{exc}。请稍后重试，或在 .env 中配置 GITHUB_TOKEN。"
