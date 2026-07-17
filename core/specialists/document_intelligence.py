"""Deterministic invoice, bill, receipt, and contract field extraction."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .contracts import SpecialistResult


@dataclass(frozen=True)
class DocumentIntelligence:
    document_type: str
    result: SpecialistResult


TYPE_LABELS = {
    "invoice": "发票",
    "receipt": "收据",
    "bill": "账单",
    "contract": "合同/协议",
    "general": "普通文档",
}


def _document_type(text: str) -> str:
    normalized = text.casefold()
    signals = {
        "contract": ("合同", "协议", "甲方", "乙方", "contract", "agreement", "party a", "party b"),
        "invoice": ("发票", "invoice", "价税合计", "税额", "购买方", "销售方"),
        "receipt": ("收据", "receipt", "收款", "已支付", "payment received"),
        "bill": ("账单", "bill", "应付金额", "amount due", "到期付款", "statement"),
    }
    scores = {kind: sum(signal in normalized for signal in words) for kind, words in signals.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] else "general"


def _first(text: str, patterns: tuple[str, ...]) -> str:
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
        if match:
            return " ".join(match.group(1).strip().split())[:200]
    return "未可靠识别"


def _dates(text: str) -> list[str]:
    values = re.findall(r"\b20\d{2}(?:[-/.年]\d{1,2})(?:[-/.月]\d{1,2}日?)?\b", text)
    return list(dict.fromkeys(values))[:8]


def _money(text: str, labels: str) -> str:
    number = r"([¥￥$]?\s*(?:CNY|RMB|USD)?\s*[0-9][0-9,]*(?:\.\d{1,2})?)"
    return _first(text, (rf"(?:{labels})\s*[:：|]?\s*{number}",))


def _line_with_signal(text: str, signals: tuple[str, ...]) -> str:
    for line in (" ".join(item.split()) for item in text.splitlines()):
        if line and any(signal.casefold() in line.casefold() for signal in signals):
            return line[:240]
    return ""


def _transaction_sections(text: str, kind: str) -> dict[str, list[str]]:
    document_number = _first(
        text,
        (
            r"(?:发票号码|发票号|票据号|收据号|账单号|invoice\s*(?:no\.?|number)|receipt\s*(?:no\.?|number))\s*[:：#|·]?\s*([A-Z0-9-]{4,40})",
        ),
    )
    document_date = _first(text, (r"(?:开票日期|交易日期|账单日期|日期|date)\s*[:：|]\s*([^\n|]{4,30})",))
    seller = _first(text, (r"(?:销售方|收款方|商户|merchant|seller)\s*[:：|]\s*([^\n|]{2,100})",))
    buyer = _first(text, (r"(?:购买方|付款方|客户|customer|buyer)\s*[:：|]\s*([^\n|]{2,100})",))
    common = [
        f"单据编号：{document_number}",
        f"日期：{document_date}",
        f"总金额：{_money(text, '价税合计|合计|总计|应付金额|实付金额|金额|amount due|grand total|total')}",
    ]
    parties = [
        f"销售方/收款方：{seller}",
        f"购买方/付款方：{buyer}",
    ]
    tax_id = _first(text, (r"(?:纳税人识别号|税号|tax id)\s*[:：|]?\s*([A-Z0-9-]{8,30})",))
    tax = [
        f"税额：{_money(text, '税额|tax')}",
        f"税号：{tax_id}",
    ]
    sections = {"关键字段": common, "交易双方": parties}
    if kind == "invoice":
        sections["税务字段"] = tax
    if kind == "bill":
        due_date = _first(text, (r"(?:到期日|付款期限|due date)\s*[:：]?\s*([^\n]{4,40})",))
        sections["付款期限"] = [
            f"到期日：{due_date}"
        ]
    return sections


def _contract_sections(text: str) -> tuple[dict[str, list[str]], list[str]]:
    party_a = _first(text, (r"(?:甲方|第一方|party\s*a)\s*[:：]?\s*([^\n]{2,120})",))
    party_b = _first(text, (r"(?:乙方|第二方|party\s*b)\s*[:：]?\s*([^\n]{2,120})",))
    parties = [
        f"甲方/第一方：{party_a}",
        f"乙方/第二方：{party_b}",
    ]
    dates = _dates(text)
    key_dates = [f"日期候选：{value}" for value in dates] or ["未可靠识别到日期候选。"]
    amount = _money(text, "合同金额|服务费|价款|费用|总金额|contract value|fee|amount")
    risk_signals = {
        "自动续约": ("自动续约", "自动延长", "automatic renewal", "auto-renew"),
        "解除/终止": ("解除合同", "终止合同", "提前终止", "termination", "terminate"),
        "违约责任": ("违约金", "违约责任", "赔偿", "liquidated damages", "breach"),
        "责任限制": ("责任上限", "责任限制", "免责", "limitation of liability", "not liable"),
        "保密与数据": ("保密", "个人信息", "数据处理", "confidential", "personal data"),
        "争议解决": ("仲裁", "管辖法院", "适用法律", "arbitration", "governing law"),
    }
    risks: list[str] = []
    missing: list[str] = []
    for label, signals in risk_signals.items():
        clause = _line_with_signal(text, signals)
        if clause:
            risks.append(f"{label}：{clause}")
        else:
            missing.append(label)
    sections = {
        "合同主体": parties,
        "金额与关键日期": [f"金额候选：{amount}", *key_dates],
        "需重点复核的条款": risks or ["未识别到常见风险条款；这不表示合同没有风险。"],
        "未识别或需人工核对": [f"未可靠定位：{'、'.join(missing)}"] if missing else ["常见条款均找到文本候选，仍需逐条核对原文。"],
    }
    return sections, risks


def analyze_document_intelligence(text: str, filename: str, ocr_used: bool = False) -> DocumentIntelligence:
    """Extract candidates without pretending OCR or regex output is authoritative."""
    if ocr_used:
        # Windows OCR may separate every CJK glyph.  Collapse only spaces
        # between adjacent CJK characters; preserve spaces around numbers and
        # Latin text so field boundaries remain inspectable.
        text = re.sub(r"(?<=[\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])", "", text)
    kind = _document_type(text)
    warnings = ["所有字段均为自动提取候选，请与原件逐项核对；未识别不等于原件不存在。"]
    if ocr_used:
        warnings.append("本次使用 OCR，字符、金额、小数点和日期可能识别错误，应优先查看原图。")
    if kind == "contract":
        sections, _ = _contract_sections(text)
        warnings.append("合同风险提示仅用于信息整理，不构成法律意见或对合同效力的判断。")
    elif kind in {"invoice", "receipt", "bill"}:
        sections = _transaction_sections(text, kind)
    else:
        sections = {
            "识别结果": ["未可靠判断为发票、账单、收据或合同，保留为普通文档摘要。"],
            "日期候选": [*_dates(text)] or ["未可靠识别。"],
        }
    result = SpecialistResult(
        specialist="document_intelligence",
        title=f"结构化文档分析：{filename}",
        summary=f"文档类型候选：{TYPE_LABELS[kind]}。已提取可核对字段，没有执行付款、报销、签署或外部查询。",
        sections=sections,
        warnings=tuple(warnings),
        mode="ocr_read_only" if ocr_used else "read_only",
    )
    return DocumentIntelligence(kind, result)
