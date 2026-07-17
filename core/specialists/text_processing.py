"""Small deterministic extraction helpers for local text specialists.

The helpers intentionally report candidates rather than pretending to infer
facts that are absent from the text supplied by the user.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_ACTION_MARKERS = ("待办", "todo", "行动项", "负责", "跟进", "需要", "请", "完成", "截止")
_DECISION_MARKERS = ("决定", "确认", "通过", "采用", "定为", "结论")
_QUESTION_MARKERS = ("？", "?", "待确认", "未定", "讨论", "是否")
_IMPORTANT_MARKERS = ("重要", "通知", "截止", "紧急", "提醒", "变更", "上线")
_URL_PATTERN = re.compile(r"https?://[^\s)>]+", re.IGNORECASE)
_DATE_PATTERN = re.compile(
    r"(?:20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}日?|\d{1,2}月\d{1,2}日?|今天|明天|后天|本?周[一二三四五六日天]|下周[一二三四五六日天]|星期[一二三四五六日天]|月底|月末)"
    r"(?:\s*(?:上午|下午|晚上)?\s*\d{1,2}(?::\d{2}|点(?:半|\d{1,2}分?)?))?"
)
_SPEAKER_PATTERN = re.compile(
    r"^\s*(?:\[?\d{1,2}:\d{2}\]?\s*)?(?P<speaker>[\u4e00-\u9fffA-Za-z0-9_\-]{1,20})\s*[：:]\s*(?P<content>.+)$"
)
_NOISE_MESSAGES = {"收到", "好的", "好", "ok", "okay", "了解", "明白", "+1", "谢谢", "辛苦了"}
_NON_SPEAKER_LABELS = {"重要通知", "通知", "待办", "行动项", "资料", "链接", "决定", "结论", "问题", "风险", "备注"}


@dataclass(frozen=True)
class ParsedLine:
    raw: str
    speaker: str = ""
    content: str = ""


def normalise_text(text: str) -> str:
    cleaned = "\n".join(line.strip() for line in text.replace("\r\n", "\n").split("\n"))
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def nonempty_lines(text: str) -> list[str]:
    return [line for line in normalise_text(text).splitlines() if line]


def unique(items: list[str], limit: int = 8) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        normalized = item.strip()
        key = normalized.casefold()
        if normalized and key not in seen:
            result.append(normalized)
            seen.add(key)
        if len(result) >= limit:
            break
    return result


def matching_lines(lines: list[str], markers: tuple[str, ...], limit: int = 8) -> list[str]:
    return unique([line for line in lines if any(marker.casefold() in line.casefold() for marker in markers)], limit)


def links_in_text(text: str, limit: int = 8) -> list[str]:
    return unique(_URL_PATTERN.findall(text), limit)


def concise_summary(text: str, limit: int = 3) -> str:
    """Return the leading non-empty statements without inventing a paraphrase."""
    lines = nonempty_lines(text)
    if not lines:
        return "未提供可供分析的文本。"
    selected = [line.rstrip("。；;") for line in lines[:limit]]
    return "；".join(selected)


def action_candidates(lines: list[str]) -> list[str]:
    return matching_lines(lines, _ACTION_MARKERS)


def decision_candidates(lines: list[str]) -> list[str]:
    return matching_lines(lines, _DECISION_MARKERS)


def question_candidates(lines: list[str]) -> list[str]:
    return matching_lines(lines, _QUESTION_MARKERS)


def important_candidates(lines: list[str]) -> list[str]:
    return matching_lines(lines, _IMPORTANT_MARKERS)


def content_after_instruction(text: str, instruction_markers: tuple[str, ...]) -> str:
    """Drop only an obvious request preamble, preserving the supplied source text."""
    normalized = normalise_text(text)
    lines = normalized.splitlines()
    if not lines:
        return ""
    first = lines[0].strip()
    if any(marker.casefold() in first.casefold() for marker in instruction_markers):
        if "：" in first or ":" in first:
            delimiter = "：" if "：" in first else ":"
            _, inline = first.split(delimiter, 1)
            return normalise_text("\n".join(([inline] if inline.strip() else []) + lines[1:]))
        if len(lines) > 1:
            return normalise_text("\n".join(lines[1:]))
        return ""
    return normalized


def parse_lines(lines: list[str]) -> list[ParsedLine]:
    parsed: list[ParsedLine] = []
    for line in lines:
        match = _SPEAKER_PATTERN.match(line)
        if match and match.group("speaker") not in _NON_SPEAKER_LABELS:
            parsed.append(ParsedLine(line, match.group("speaker"), match.group("content").strip()))
        else:
            parsed.append(ParsedLine(line, "", line.strip()))
    return parsed


def meaningful_lines(parsed: list[ParsedLine]) -> list[ParsedLine]:
    return [
        item for item in parsed
        if item.content.casefold().strip("。！!~～ ") not in _NOISE_MESSAGES and len(item.content.strip()) > 1
    ]


def participant_summary(parsed: list[ParsedLine]) -> str:
    names = unique([item.speaker for item in parsed if item.speaker], limit=20)
    if not names:
        return "未从文本格式中识别到发言人；可使用“姓名：内容”格式提高识别率。"
    return f"识别到 {len(names)} 位发言人：{'、'.join(names)}。"


def deadline_in_line(line: str) -> str:
    matches = _DATE_PATTERN.findall(line)
    return "、".join(unique(matches, limit=3)) or "未明确"


def owner_in_line(item: ParsedLine) -> str:
    content = item.content
    if item.speaker and re.search(r"(?:我来|我负责|我会|我跟进|我处理|我提交|我整理)", content):
        return item.speaker
    explicit = re.search(
        r"(?:由|请|让)?\s*([\u4e00-\u9fffA-Za-z0-9_\-]{1,12})\s*(?:负责|跟进|处理|完成|提交|整理|确认|回复)",
        content,
    )
    if explicit:
        return explicit.group(1)
    return "未明确"


def structured_actions(parsed: list[ParsedLine], limit: int = 8) -> list[str]:
    candidates = []
    for item in parsed:
        content = item.content
        assigned = owner_in_line(item) != "未明确"
        explicit_task = bool(re.search(r"(?:待办|todo|行动项|我来|我负责|负责|跟进)", content, re.IGNORECASE))
        requested_action = bool(
            re.search(
                r"(?:请|麻烦|需要).{0,16}(?:回复|确认|提交|完成|处理|跟进|提供|更新|检查|核对|整理|发送|准备|交付)",
                content,
            )
        )
        leading_action = bool(
            re.match(r"\s*(?:回复|提交|完成|处理|跟进|提供|更新|检查|核对|整理|发送|准备|交付)", content)
        )
        is_question = "?" in content or "？" in content or "是否" in content
        if (assigned or explicit_task or requested_action or leading_action) and (not is_question or assigned or requested_action):
            candidates.append(item)
    result = []
    for item in candidates:
        result.append(
            f"事项：{item.content}｜负责人：{owner_in_line(item)}｜截止：{deadline_in_line(item.content)}"
        )
    return unique(result, limit)


def reply_candidates(parsed: list[ParsedLine], limit: int = 8) -> list[str]:
    candidates = []
    for item in parsed:
        content = item.content
        if (
            "@我" in content
            or re.search(r"(?:请|麻烦|需要).{0,16}(?:回复|确认)", content)
            or re.search(r"谁能|是否", content)
        ):
            candidates.append(item.raw)
    return unique(candidates, limit)


def contextual_links(parsed: list[ParsedLine], limit: int = 8) -> list[str]:
    results = []
    for item in parsed:
        for url in links_in_text(item.content):
            context = item.content.replace(url, "").strip(" -—：:") or "未提供说明"
            speaker = f"{item.speaker}：" if item.speaker else ""
            results.append(f"{url}｜上下文：{speaker}{context}")
    return unique(results, limit)


def input_statistics(parsed: list[ParsedLine], meaningful: list[ParsedLine]) -> str:
    speaker_count = len({item.speaker for item in parsed if item.speaker})
    ignored = len(parsed) - len(meaningful)
    return f"共 {len(parsed)} 条非空记录；识别发言人 {speaker_count} 位；过滤简短确认/噪声 {ignored} 条。"
