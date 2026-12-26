"""文献综述生成：跨多篇论文检索 → LLM 归纳大纲 → 逐节带 [S#] 引用成文。

所有引用编号全局对应 ``library.search`` 返回的 sources 顺序，
经 ``guardrails.validate_citations`` 校验后，前端可一键跳回原文页码。
"""

from __future__ import annotations

import logging
import re

from app.core.guardrails import sanitize, validate_citations
from app.core.llm import LLMError, get_llm
from app.core.prompts import (
    REVIEW_OUTLINE_PROMPT,
    REVIEW_SECTION_PROMPT,
    REFUSAL_TEXT,
    format_sources,
)
from app.schemas import ReviewResponse, ReviewSection, Source
from app.utils.text import truncate

logger = logging.getLogger(__name__)

_CITE_RE = re.compile(r"\[S(\d+)\]")
_LEADING_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s*[^\n]*\n+")


def _compose_mock_review(topic: str, sources: list[Source]) -> str:
    """离线模式：不做生成，按论文分组回放检索原文，天然抗幻觉。"""
    by_paper: dict[str, list[Source]] = {}
    for src in sources:
        by_paper.setdefault(src.paper_id, []).append(src)
    lines = [f"# 文献综述：{topic}", "", "> 当前未配置 `LLM_API_KEY`，按抗幻觉策略回放检索原文（离线抽取模式）。", ""]
    idx = 1
    for pid, group in by_paper.items():
        title = group[0].paper_title or pid
        lines.append(f"## 《{truncate(title, 80)}》")
        lines.append("")
        for src in group[:4]:
            page = f"p.{src.page}" + (f"-{src.page_end}" if src.page_end != src.page else "")
            path = " > ".join(src.heading_path) if src.heading_path else ""
            loc = f"{page}" + (f"（{path}）" if path else "")
            lines.append(f"- `[S{idx}]` {loc}：{truncate(src.quote, 220)}")
            idx += 1
        lines.append("")
    return "\n".join(lines).strip()


def _extract_section_text(raw: object, fallback: str) -> str:
    if isinstance(raw, dict):
        text = raw.get("text")
        if isinstance(text, str) and text.strip():
            return text.strip()
    return fallback


def _strip_leading_heading(text: str) -> str:
    """模型偶尔会重复输出小节标题，剥除开头的 ATX 标题行，避免与系统添加的标题重复。"""
    return _LEADING_HEADING_RE.sub("", text, count=1).lstrip()


def _dedupe_adjacent_headings(markdown: str) -> str:
    """折叠相邻的相同标题行（模型偶尔重复输出标题时的最终兜底）。"""
    lines = markdown.split("\n")
    out: list[str] = []
    prev: str | None = None
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
        if m:
            cur = m.group(1).strip()
            if cur == prev:
                i += 1
                while i < len(lines) and lines[i].strip() == "":
                    i += 1
                continue
            prev = cur
        elif line.strip():
            prev = None
        out.append(line)
        i += 1
    return "\n".join(out)


async def generate_review(library, paper_ids: list[str], topic: str) -> ReviewResponse:
    topic = (topic or "").strip() or "研究主题"
    paper_ids = [p for p in (paper_ids or []) if p]

    sources: list[Source] = await library.search(topic, paper_ids, top_k=24)
    llm = get_llm()
    mode = "live" if llm.live else "mock"
    warnings: list[str] = []

    if not sources:
        return ReviewResponse(
            topic=topic,
            markdown=REFUSAL_TEXT,
            sections=[],
            sources=[],
            paper_ids=paper_ids,
            mode=mode,
            warnings=["未检索到与该主题相关的证据，建议换用更具体的术语或英文关键词。"],
        )

    if not llm.live:
        return ReviewResponse(
            topic=topic,
            markdown=_compose_mock_review(topic, sources),
            sections=[],
            sources=sources,
            paper_ids=paper_ids,
            mode=mode,
        )

    source_block = format_sources(sources)
    paper_count = len({s.paper_id for s in sources})

    # 1) 生成大纲
    try:
        outline = await llm.complete_json(
            [
                {"role": "system", "content": "你是学术综述助手，只输出合法 JSON。"},
                {
                    "role": "user",
                    "content": REVIEW_OUTLINE_PROMPT.format(
                        topic=topic, n=paper_count, sources=source_block
                    ),
                },
            ]
        )
    except (LLMError, ValueError, TypeError) as exc:
        logger.warning("综述大纲生成失败，降级单节: %s", exc)
        outline = {"sections": [{"title": "综述", "focus": topic, "source_indices": []}]}
        warnings.append(f"大纲生成异常，已降级为单节综述：{exc}")

    sections_raw = outline.get("sections") or []
    if not isinstance(sections_raw, list) or not sections_raw:
        sections_raw = [{"title": "综述", "focus": topic, "source_indices": []}]

    parts: list[str] = []
    section_objs: list[ReviewSection] = []
    for sec in sections_raw[:6]:
        if not isinstance(sec, dict):
            continue
        title = str(sec.get("title") or "未命名小节").strip()[:60]
        focus = str(sec.get("focus") or "").strip()
        # 2) 生成该节正文（始终传全部 sources，保持全局 [S#] 编号一致）
        try:
            data = await llm.complete_json(
                [
                    {"role": "system", "content": "你是学术综述助手，只输出合法 JSON。"},
                    {
                        "role": "user",
                        "content": REVIEW_SECTION_PROMPT.format(
                            title=title, focus=focus or topic, topic=topic, sources=source_block
                        ),
                    },
                ]
            )
            body = _strip_leading_heading(_extract_section_text(data, ""))
        except (LLMError, ValueError, TypeError) as exc:
            logger.warning("综述小节「%s」生成失败: %s", title, exc)
            body = ""
            warnings.append(f"小节「{title}」生成异常：{exc}")
        if not body:
            # 降级：抽取该节关联来源的原文片段
            idxs = sec.get("source_indices") if isinstance(sec.get("source_indices"), list) else []
            picked = [sources[i - 1] for i in idxs if isinstance(i, int) and 1 <= i <= len(sources)]
            picked = picked or sources[:5]
            body = "\n".join(
                f"- {truncate(s.quote, 200)} [S{sources.index(s) + 1}]" for s in picked
            )
        # 3) 引用校验：清除越界 [S#]，统计覆盖率
        cleaned, report = validate_citations(body, sources)
        warnings.extend(report.warnings)
        if cleaned.strip():
            parts.append(f"## {title}\n\n{cleaned}")
            section_objs.append(ReviewSection(title=title, focus=focus))

    if not parts:
        parts.append(f"## 综述\n\n{truncate(sources[0].quote, 300)} [S1]")
        section_objs.append(ReviewSection(title="综述", focus=topic))

    markdown = sanitize(
        _dedupe_adjacent_headings(f"# 文献综述：{topic}\n\n" + "\n\n".join(parts))
    )

    # 4) 汇总实际被引用的来源（去重、保序），供前端溯源展示与跳转
    cited = []
    seen: set[int] = set()
    for m in _CITE_RE.findall(markdown):
        i = int(m)
        if 1 <= i <= len(sources) and i not in seen:
            seen.add(i)
            cited.append(sources[i - 1].model_copy(update={"cite_no": i}))

    return ReviewResponse(
        topic=topic,
        markdown=markdown,
        sections=section_objs,
        sources=cited,
        paper_ids=paper_ids,
        mode=mode,
        warnings=sorted(set(warnings)),
    )
