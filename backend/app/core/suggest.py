"""为单篇论文动态生成「示例问题」。

优先调用在线 LLM 生成贴合论文内容的问题；LLM 不可用或失败时退化为
基于标题 / 摘要 / 大纲的确定性模板，保证每篇论文给出的问题都不同，
且零配置（无密钥）环境下也能演示。
"""

from __future__ import annotations

import logging

from app.core.llm import get_llm, parse_json_loose
from app.core.prompts import SUGGEST_QUESTIONS_PROMPT

logger = logging.getLogger(__name__)


async def suggest_questions(meta, *, nonce: int = 0) -> tuple[list[str], str]:
    """返回 (questions, mode)。mode 为 'live' 或 'fallback'。"""
    title = (getattr(meta, "title", None) or "这篇论文").strip() or "这篇论文"
    abstract = (getattr(meta, "abstract", None) or "")[:1500]
    outline_nodes = getattr(meta, "outline", None) or []
    outline_lines = [
        getattr(n, "title", "") for n in outline_nodes[:15] if getattr(n, "title", "")
    ]
    outline = "\n".join(outline_lines) or "（无）"

    user = SUGGEST_QUESTIONS_PROMPT.format(title=title, abstract=abstract, outline=outline)
    if nonce:
        user += f"\n\n（这是第 {nonce + 1} 次生成，请给出与之前不同的问题）"

    try:
        llm = get_llm()
        if llm.live:
            raw = await llm.complete(
                [
                    {"role": "system", "content": "你是科研阅读助手，只输出 JSON。"},
                    {"role": "user", "content": user},
                ],
                temperature=0.9,
                json_mode=True,
            )
            data = parse_json_loose(raw)
            questions = data.get("questions")
            if isinstance(questions, list) and questions:
                cleaned = [str(q).strip() for q in questions if str(q).strip()]
                if cleaned:
                    return cleaned[:6], "live"
    except Exception as exc:  # noqa: BLE001 - 任何 LLM 异常都降级，不阻塞 UI
        logger.warning("suggest_questions LLM 调用失败，降级为模板: %s", exc)

    return _fallback(meta, nonce), "fallback"


def _fallback(meta, nonce: int) -> list[str]:
    """确定性兜底：用论文真实标题与大纲标题拼问题，保证每篇不同。"""
    title = (getattr(meta, "title", None) or "这篇论文").strip() or "这篇论文"
    headings = [
        getattr(n, "title", "")
        for n in (getattr(meta, "outline", None) or [])
        if getattr(n, "title", "") and getattr(n, "level", 0)
    ][:8]

    pool = [
        f"《{title}》的核心方法与主要贡献是什么？",
        f"《{title}》的实验设置、数据集与关键结论是什么？",
    ]
    if headings:
        pool.append(f"论文中「{headings[nonce % len(headings)]}」部分讲了什么？关键结论是什么？")
        second = headings[(nonce + 2) % len(headings)]
        pool.append(f"关于「{second}」，论文给出了哪些具体方法、数据或对比？")
    else:
        pool.append(f"《{title}》相比已有工作的创新点体现在哪里？")
        pool.append(f"《{title}》的局限性与 Future Work 有哪些？")

    # 去重后补足 4 条
    seen: list[str] = []
    for item in pool:
        if item not in seen:
            seen.append(item)
    while len(seen) < 4:
        seen.append(f"《{title}》的局限性与 Future Work 有哪些？")

    # 按 nonce 轮换，让「换一批」在兜底模式下也有变化
    rot = nonce % len(seen)
    return (seen[rot:] + seen[:rot])[:4]
