"""检索增强问答（RAG）。

两种执行路径共用同一套溯源结构：
- live：调用大模型流式生成，回答必须逐句标注 [S#]；
- mock：离线抽取式回答，直接引用检索原文，保证无密钥也能演示完整链路。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator

from app.core.guardrails import ensure_sources, sanitize, validate_citations
from app.core.llm import LLMError, get_llm
from app.core.prompts import (
    ANSWERABILITY_PROMPT,
    CITATION_REPAIR_PROMPT,
    RAG_USER_TEMPLATE,
    REFUSAL_TEXT,
    SYSTEM_PROMPT,
    format_sources,
)
from app.schemas import ChatMessage, Source
from app.utils.text import truncate

logger = logging.getLogger(__name__)


def build_messages(question: str, sources: list[Source], history: list[ChatMessage]) -> list[dict]:
    messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
    for msg in history[-6:]:
        messages.append({"role": msg.role, "content": msg.content})
    messages.append(
        {
            "role": "user",
            "content": RAG_USER_TEMPLATE.format(sources=format_sources(sources), question=question),
        }
    )
    return messages


def compose_mock_answer(question: str, sources: list[Source]) -> str:
    """离线抽取式回答：不做生成，只做证据组织，天然抗幻觉。"""
    if not sources:
        return ensure_sources("", [])
    lines = ["**基于检索原文的回答（离线抽取模式）**", ""]
    for i, src in enumerate(sources[:5], start=1):
        path = " > ".join(src.heading_path) if src.heading_path else ""
        page_part = f"p.{src.page}" + (f"-{src.page_end}" if src.page_end != src.page else "")
        location = f"《{src.paper_title}》{page_part}"
        if path:
            location += f"（{path}）"
        lines.append(f"- `[S{i}]` {location}：" + truncate(src.quote, 260))
    lines.append("")
    lines.append(
        f"> 说明：当前未配置 `LLM_API_KEY`，按抗幻觉策略直接回放原文（问题：{truncate(question, 60)}）。"
        "配置 DeepSeek / Qwen / GPT 等 OpenAI 兼容密钥后，将自动切换为大模型综述，并保留同样的 [S#] 溯源标注。"
    )
    return "\n".join(lines)


_CONTRIBUTION_MARKERS = (
    "we propose",
    "we present",
    "we introduce",
    "in this paper",
    "our contributions",
    "this paper presents",
)


def _asks_contribution(question: str) -> bool:
    return any(k in question for k in ("贡献", "创新", "主要工作", "核心工作")) or "contribution" in question.lower()


def _has_contribution_evidence(sources: list[Source]) -> bool:
    corpus = " ".join(src.quote.lower() for src in sources)
    return any(marker in corpus for marker in _CONTRIBUTION_MARKERS)


async def check_answerability(question: str, sources: list[Source]) -> tuple[bool, str]:
    """在线模式的可回答性审查：证据不足时先拒答，而不是让模型自由发挥。"""
    llm = get_llm()
    if not llm.live or not sources:
        return True, ""
    messages = [
        {"role": "system", "content": ANSWERABILITY_PROMPT},
        {
            "role": "user",
            "content": f"<SOURCES>\n{format_sources(sources[:6])}\n</SOURCES>\n\n<QUESTION>\n{question}\n</QUESTION>",
        },
    ]
    try:
        data = await llm.complete_json(messages)
    except LLMError as exc:
        logger.warning("可回答性审查失败，按可回答处理: %s", exc)
        return True, ""
    value = data.get("answerable")
    if value is False or str(value).strip().lower() in {"false", "no", "0"}:
        return False, str(data.get("missing") or "").strip()
    return True, ""


async def stream_answer(
    question: str,
    sources: list[Source],
    history: list[ChatMessage] | None = None,
    structured_note: str | None = None,
) -> AsyncGenerator[tuple[str, dict], None]:
    """流式产出 ("token", {...}) 与最后的 ("final", {...})。

    ``structured_note``：本次回答由结构化工具（引用图谱 / 版本差异 / 图表 / 译文）产出时
    传入的说明。这类结论来自论文数据本身而非正文摘录，因此跳过「原文证据不足」拒答
    与引用覆盖率门限，避免把已完成的图谱任务误判为无法回答。
    """
    history = history or []
    if structured_note:
        for i in range(0, len(structured_note), 12):
            yield "token", {"text": structured_note[i : i + 12]}
        yield (
            "final",
            {
                "answer": structured_note,
                "guardrails": {
                    "unknown_citations": [],
                    "coverage": 1.0,
                    "structured": True,
                    "warnings": ["本次回答由结构化工具直接计算，结论可回溯到图谱 / 对比数据，不适用正文引用覆盖率门限。"],
                },
            },
        )
        return
    if not sources:
        text = ensure_sources("", sources)
        for i in range(0, len(text), 12):
            yield "token", {"text": text[i : i + 12]}
        yield (
            "final",
            {"answer": text, "guardrails": {"warnings": ["无检索结果，已按抗幻觉策略拒答"], "coverage": 0.0}},
        )
        return

    llm = get_llm()
    soft_warning: str | None = None
    if llm.live:
        answerable, missing = await check_answerability(question, sources)
        if not answerable:
            # 审查只看前几条来源，可能漏掉摘要里的贡献陈述：有直接贡献证据时继续作答。
            if _asks_contribution(question) and _has_contribution_evidence(sources):
                soft_warning = "可回答性审查提示：" + (missing or "证据与问题部分不匹配") + "；已按来源中的贡献陈述作答。"
            else:
                text = REFUSAL_TEXT + (f"\n\n缺失信息：{missing}" if missing else "")
                for i in range(0, len(text), 12):
                    yield "token", {"text": text[i : i + 12]}
                yield (
                    "final",
                    {
                        "answer": text,
                        "guardrails": {
                            "unknown_citations": [],
                            "coverage": 0.0,
                            "warnings": ["可回答性审查未通过：" + (missing or "证据与问题不匹配")],
                        },
                    },
                )
                return
    if llm.live:
        buffer: list[str] = []
        try:
            async for token in llm.stream(build_messages(question, sources, history)):
                buffer.append(token)
                yield "token", {"text": token}
            raw = "".join(buffer)
        except LLMError as exc:
            logger.warning("在线模型失败，降级离线模式: %s", exc)
            raw = compose_mock_answer(question, sources)
            for i in range(0, len(raw), 12):
                yield "token", {"text": raw[i : i + 12]}
    else:
        raw = compose_mock_answer(question, sources)
        for i in range(0, len(raw), 12):
            chunk = raw[i : i + 12]
            yield "token", {"text": chunk}

    answer = sanitize(raw)
    answer, report = validate_citations(answer, sources)

    # 在线回答先尝试一次非流式引用修复；前端会以 final 中的安全版本替换流式原文。
    if llm.live and (report.unknown_citations or report.citation_coverage < 0.6):
        repair_messages = build_messages(question, sources, history) + [
            {"role": "assistant", "content": raw},
            {"role": "user", "content": CITATION_REPAIR_PROMPT},
        ]
        try:
            repaired_raw = await llm.complete(repair_messages, temperature=0.0)
            repaired, repaired_report = validate_citations(sanitize(repaired_raw), sources)
            if (
                not repaired_report.unknown_citations
                and repaired_report.citation_coverage >= report.citation_coverage
            ):
                answer, report = repaired, repaired_report
                report.warnings.append("已执行一次引用约束修复。")
        except LLMError as exc:
            logger.warning("引用修复失败，保留清洗后的回答: %s", exc)

    # 硬门限：修复后仍严重缺乏引用时，不用生成式回答，降级为纯证据组织。
    if llm.live and report.citation_coverage < 0.35:
        answer, report = validate_citations(compose_mock_answer(question, sources), sources)
        report.warnings.append("在线回答未通过引用覆盖率门限，已切换为纯证据回答。")

    warnings = ([soft_warning] if soft_warning else []) + report.warnings
    yield (
        "final",
        {
            "answer": answer,
            "guardrails": {
                "unknown_citations": report.unknown_citations,
                "coverage": report.citation_coverage,
                "warnings": warnings,
            },
        },
    )
