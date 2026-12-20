"""学术安全 Guardrails。

- 引用校验：回答中出现的 [S#] 必须能在本次检索结果中找到，否则视为幻觉引用并清除；
- 覆盖度检查：事实性句子缺少引用的比例过高时，自动追加风险提示；
- 安全清洗：剔除可能的脚本注入片段。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.schemas import Source

CITE_TOKEN_RE = re.compile(r"\[S(\d+)\]")
SCRIPT_RE = re.compile(r"<\s*script.*?<\s*/\s*script\s*>", re.IGNORECASE | re.DOTALL)


@dataclass
class GuardrailReport:
    unknown_citations: list[str] = field(default_factory=list)
    citation_coverage: float = 0.0
    warnings: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.unknown_citations and self.citation_coverage >= 0.5


def sanitize(text: str) -> str:
    return SCRIPT_RE.sub("", text).strip()


def validate_citations(answer: str, sources: list[Source]) -> tuple[str, GuardrailReport]:
    """校验并修复回答中的引用标注，返回 (修复后回答, 报告)。"""
    report = GuardrailReport()
    if not answer.strip():
        return answer, report

    valid = {str(i) for i in range(1, len(sources) + 1)}
    unknown: list[str] = []

    def replace(match: re.Match[str]) -> str:
        idx = match.group(1)
        if idx in valid:
            return match.group(0)
        unknown.append(f"S{idx}")
        return ""

    cleaned = CITE_TOKEN_RE.sub(replace, answer)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\[\s*\]", "", cleaned)
    report.unknown_citations = sorted(set(unknown))

    # 覆盖率按「逻辑条目」统计：标题/引用卡片/提示块不计入，列表项按整条计算
    items = [item.strip() for item in re.split(r"\n(?=\s*(?:[-*]|\d+\.)\s)", cleaned)]
    content_items = [item for item in items if item and not item.lstrip().startswith((">", "#", "```", "|"))]
    if content_items:
        cited = sum(1 for item in content_items if CITE_TOKEN_RE.search(item))
        report.citation_coverage = round(cited / len(content_items), 3)

    if report.unknown_citations:
        report.warnings.append("已移除无法溯源的引用标注：" + "、".join(report.unknown_citations))
    if report.citation_coverage < 0.6:
        report.warnings.append("回答的引用覆盖率偏低，请点击来源卡片二次核对原文。")
        cleaned += (
            f"\n\n> ⚠️ 该回答的引用覆盖率偏低（{report.citation_coverage:.0%}），请以来源卡片中的原文为准。"
        )
    return cleaned.strip(), report


def ensure_sources(answer: str, sources: list[Source]) -> str:
    """来源为空时强制拒答，避免大模型凭空作答。"""
    if sources:
        return answer
    from app.core.prompts import REFUSAL_TEXT

    return REFUSAL_TEXT
