"""Task Planning：把用户问题动态拆解为工具调用序列。

策略：
- 优先使用大模型规划（结构化 JSON），失败时回退到确定性规则规划；
- 规则规划覆盖赛题高频意图（图谱 / 去重 / Future Work / 图表转换 / 翻译），
  保证无 Key 或模型抖动时流程依然可复现。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from app.core.library import Library
from app.core.llm import get_llm
from app.core.prompts import PLANNER_PROMPT
from app.utils.text import stable_id

logger = logging.getLogger(__name__)

KNOWN_TOOLS = {
    "search_literature",
    "paper_outline",
    "read_page",
    "citation_graph",
    "future_work",
    "compare_versions",
    "table_to_diagram",
    "translate_range",
}

INTENT_PATTERNS: list[tuple[str, str]] = [
    (
        r"图谱|引用关系|基石|核心文献|pagerank|中心性|引用网络|"
        r"citation\s*graph|reference\s*graph|bridge|most\s+cited|core\s+(paper|reference)",
        "citation_graph",
    ),
    (
        r"去重|重复|版本|v1|v7|差异|diff|同源|arXiv 版本|"
        r"dedup|duplicate|same\s+(paper|submission|version)|between\s+versions|what\s+changed",
        "compare_versions",
    ),
    (r"未来工作|future\s*work|future\s*direction|展望|研究机会|局限性|limitation", "future_work"),
    (r"表格|图表|tikz|mermaid|可视化|画图|柱状图|\btable\b", "table_to_diagram"),
    (r"翻译|中文|中英|对照|译文", "translate_range"),
    (r"大纲|目录|章节|结构|outline", "paper_outline"),
]


@dataclass
class PlannedStep:
    id: str
    title: str
    tool: str | None
    args: dict = field(default_factory=dict)


def heuristic_plan(question: str, paper_ids: list[str], library: Library) -> list[PlannedStep]:
    steps: list[PlannedStep] = [
        PlannedStep(
            id=stable_id("s", "search", question, size=8),
            title="混合检索：Dense + BM25 双路召回并做 RRF 融合",
            tool="search_literature",
            args={"query": question, "paper_ids": paper_ids, "top_k": 8},
        )
    ]
    lowered = question.lower()
    for pattern, tool in INTENT_PATTERNS:
        if not re.search(pattern, lowered, re.IGNORECASE):
            continue
        if tool == "table_to_diagram":
            table_block = _first_table(library, paper_ids)
            if not table_block:
                continue
            target = "tikz" if "tikz" in lowered else "mermaid"
            steps.append(
                PlannedStep(
                    id=stable_id("s", tool, question, size=8),
                    title=f"表格转 {target.upper()}：定位第 {table_block[1]} 页表格并生成可编译源码",
                    tool=tool,
                    args={"paper_id": table_block[0], "block_id": table_block[2], "target": target},
                )
            )
        elif tool == "translate_range":
            pid = paper_ids[0] if paper_ids else ""
            if not pid:
                continue
            steps.append(
                PlannedStep(
                    id=stable_id("s", tool, question, size=8),
                    title="生成中英对照译文（段落级对齐）",
                    tool=tool,
                    args={"paper_id": pid, "page_from": 1, "page_to": 2},
                )
            )
        elif tool in ("citation_graph", "compare_versions", "future_work"):
            steps.append(
                PlannedStep(
                    id=stable_id("s", tool, question, size=8),
                    title={
                        "citation_graph": "构建局域引用图谱并计算 PageRank / 共被引",
                        "compare_versions": "语义去重：识别同源版本并生成差异摘要",
                        "future_work": "抽取并聚类 Future Work / 局限性",
                    }[tool],
                    tool=tool,
                    args={"paper_ids": paper_ids},
                )
            )
        elif tool == "paper_outline" and paper_ids:
            steps.append(
                PlannedStep(
                    id=stable_id("s", tool, question, size=8),
                    title="读取标题树，建立章节级定位",
                    tool=tool,
                    args={"paper_id": paper_ids[0]},
                )
            )
        if len(steps) >= 4:
            break
    return steps[:4]


async def model_plan(question: str, paper_ids: list[str], library: Library) -> list[PlannedStep]:
    """用大模型做动态规划；解析失败或工具非法时抛异常由上层回退。"""
    llm = get_llm()
    if not llm.live:
        raise RuntimeError("LLM 未启用")
    scope = (
        ", ".join(f"{pid}:{library.get(pid).meta.title[:40]}" for pid in paper_ids if library.get(pid))
        or "（全部已入库论文）"
    )
    data = await llm.complete_json(
        [
            {"role": "system", "content": "你是严谨的任务规划器，只输出 JSON。"},
            {"role": "user", "content": PLANNER_PROMPT.format(question=question, paper_scope=scope)},
        ]
    )
    raw_steps = data.get("steps") or []
    steps: list[PlannedStep] = []
    for idx, item in enumerate(raw_steps[:4]):
        if not isinstance(item, dict):
            continue
        tool = str(item.get("tool") or "").strip()
        if tool not in KNOWN_TOOLS:
            continue
        args = item.get("args") if isinstance(item.get("args"), dict) else {}
        args = {**_default_args(tool, question, paper_ids), **args}
        title = str(item.get("title") or tool)
        steps.append(
            PlannedStep(id=stable_id("s", tool, title, str(idx), size=8), title=title, tool=tool, args=args)
        )
    if not steps:
        raise RuntimeError("模型未给出合法步骤")
    return steps


async def make_plan(question: str, paper_ids: list[str], library: Library) -> tuple[list[PlannedStep], str]:
    """返回 (步骤列表, 规划来源)。"""
    try:
        steps = await model_plan(question, paper_ids, library)
        return steps, "llm"
    except Exception as exc:  # noqa: BLE001 - 规划失败必须能降级
        logger.debug("模型规划失败，使用规则规划: %s", exc)
        return heuristic_plan(question, paper_ids, library), "rule"


def _default_args(tool: str, question: str, paper_ids: list[str]) -> dict:
    if tool == "search_literature":
        return {"query": question, "paper_ids": paper_ids, "top_k": 8}
    if tool == "paper_outline":
        return {"paper_id": paper_ids[0] if paper_ids else ""}
    if tool == "table_to_diagram":
        return {"paper_id": paper_ids[0] if paper_ids else "", "target": "mermaid"}
    if tool == "translate_range":
        return {"paper_id": paper_ids[0] if paper_ids else "", "page_from": 1, "page_to": 2}
    return {"paper_ids": paper_ids}


def _first_table(library: Library, paper_ids: list[str]) -> tuple[str, int, str] | None:
    for pid in paper_ids:
        record = library.get(pid)
        if not record:
            continue
        for block in record.parsed.blocks:
            if block.get("type") == "table":
                return pid, block["page"], block["id"]
    return None
