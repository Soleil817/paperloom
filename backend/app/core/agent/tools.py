"""Agent 工具层（Function Calling 的工具注册表）。

每个工具都有：
- 名称 / 中文描述 / JSON Schema（可直出给支持 function calling 的模型）；
- 统一的异步实现，返回 ``{"summary": str, "data": ...}``，便于流式展示执行细节。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from app.core.graph import build_graph, deduplicate, extract_future_work
from app.core.library import Library, chunk_body
from app.core.translate import translate_pages
from app.core.visualize import parse_table, to_mermaid, to_tikz
from app.utils.text import truncate


class AgentTools:
    def __init__(self, library: Library) -> None:
        self.library = library

    # ------------------------------------------------------------------ 检索
    async def search_literature(self, query: str, paper_ids: list[str] | None = None, top_k: int = 8) -> dict:
        sources = await self.library.search(query, paper_ids=paper_ids, top_k=top_k)
        return {
            "summary": f"混合检索命中 {len(sources)} 条原文片段（Dense + BM25 + RRF 融合）",
            "data": {"sources": [s.model_dump() for s in sources]},
        }

    # ------------------------------------------------------------------ 结构
    async def paper_outline(self, paper_id: str) -> dict:
        record = self.library.get(paper_id)
        if not record:
            return {"summary": "论文不存在", "data": {}}
        nodes = [f"{'  ' * (n.level - 1)}{n.title} (p.{n.page})" for n in record.meta.outline[:40]]
        return {
            "summary": f"读取标题树：{len(record.meta.outline)} 个节点",
            "data": {"outline": nodes, "title": record.meta.title},
        }

    async def read_page(self, paper_id: str, page: int) -> dict:
        record = self.library.get(paper_id)
        if not record:
            return {"summary": "论文不存在", "data": {}}
        # 显式读取的整页内容同样转成可溯源证据，交给最终作答阶段使用；
        # 只回灌模型上下文会让「已读到的页面」在生成与审查时被当成不存在。
        page_sources = []
        for chunk in record.chunks:
            if chunk["page"] != page:
                continue
            quote = truncate(chunk_body(chunk), 600)
            page_sources.append(
                {
                    "chunk_id": chunk["chunk_id"],
                    "paper_id": paper_id,
                    "paper_title": record.meta.title,
                    "page": chunk["page"],
                    "page_end": chunk.get("page_end", chunk["page"]),
                    "bbox": self.library.anchor_bbox(paper_id, chunk, quote),
                    "quote": quote,
                    "score": 0.95,
                    "retriever": "page",
                    "heading_path": chunk.get("heading_path", []),
                }
            )
        for info in record.parsed.pages:
            if info["page"] == page:
                text = "\n".join(b["text"] for b in info["blocks"] if b.get("text"))
                return {
                    "summary": f"读取第 {page} 页原文（{len(text)} 字符）",
                    "data": {
                        "page": page,
                        "text": truncate(text, 4000),
                        "page_sources": page_sources,
                    },
                }
        return {"summary": f"第 {page} 页不存在", "data": {}}

    # ------------------------------------------------------------------ 图谱
    async def citation_graph(self, paper_ids: list[str]) -> dict:
        graph = build_graph(self.library, paper_ids)
        top = [n for n in graph.nodes if n.kind == "seed"][:5]
        detail = "、".join(f"《{truncate(n.label, 24)}》" for n in top)
        return {
            "summary": f"构建引用图谱：{len(graph.nodes)} 节点 / {len(graph.edges)} 边；核心文献：{detail}",
            "data": {"graph": graph.model_dump(), "insights": graph.insights},
            "artifact": {"kind": "graph", "content": json.dumps(graph.model_dump(), ensure_ascii=False)},
        }

    async def future_work(self, paper_ids: list[str]) -> dict:
        result = await extract_future_work(self.library, paper_ids)
        insights = [f"共提炼 {len(result.items)} 条，聚类为 {len(result.clusters)} 个研究方向。"]
        insights += [f"[p.{item.page}] {truncate(item.text, 100)}" for item in result.items[:3]]
        return {
            "summary": f"提炼 Future Work：{len(result.items)} 条，聚类 {len(result.clusters)} 组",
            "data": {"future_work": result.model_dump(), "insights": insights},
        }

    async def compare_versions(self, paper_ids: list[str]) -> dict:
        result = await deduplicate(self.library, paper_ids)
        pairs = sum(len(g.duplicates) for g in result.groups)
        insights = [f"扫描 {result.scanned} 篇，识别 {pairs} 个同源副本。"]
        for group in result.groups[:2]:
            insights.append(
                f"主版本《{truncate(group.canonical.title, 50)}》存在 {len(group.duplicates)} 个同源副本。"
            )
            for dup in group.duplicates[:1]:
                diffs = "；".join(dup.diff_summary[:3])
                if diffs:
                    insights.append(f"与《{truncate(dup.title, 40)}》的差异：{diffs}")
        return {
            "summary": f"版本去重：识别 {pairs} 个同源副本",
            "data": {"dedup": result.model_dump(), "insights": insights},
        }

    # ------------------------------------------------------------------ 图表 / 翻译
    async def table_to_diagram(
        self, paper_id: str, block_id: str | None = None, target: str = "mermaid"
    ) -> dict:
        record = self.library.get(paper_id)
        if not record:
            return {"summary": "论文不存在", "data": {}}
        block = self.library.find_block(paper_id, block_id) if block_id else None
        if block is None or block.get("type") != "table":
            block = next((b for b in record.parsed.blocks if b.get("type") == "table"), None)
        if block is None:
            return {"summary": "未在论文中检测到表格", "data": {}}
        rows = parse_table(block)
        content = (
            to_tikz(rows, record.meta.title) if target == "tikz" else to_mermaid(rows, record.meta.title)
        )
        return {
            "summary": f"表格（第 {block['page']} 页）已转换为 {target.upper()}",
            "data": {"target": target, "content": content, "rows": rows},
            "artifact": {"kind": target, "content": content},
        }

    async def translate_range(
        self, paper_id: str, page_from: int = 1, page_to: int = 1, target_lang: str = "zh"
    ) -> dict:
        paragraphs, mode, target, source = await translate_pages(
            self.library, paper_id, page_from, page_to, target_lang
        )
        hint = ""
        if target != target_lang:
            hint = f"；原文已是{target_lang}，已自动译为{target}"
        return {
            "summary": f"翻译 p.{page_from}-{page_to} 共 {len(paragraphs)} 段（{source}→{target}，{mode} 模式）{hint}",
            "data": {
                "paragraphs": [p.model_dump() for p in paragraphs],
                "mode": mode,
                "target_lang": target,
                "source_lang": source,
            },
        }


def tool_schemas() -> list[dict[str, Any]]:
    """OpenAI function calling 风格的工具描述，可直传给支持工具调用的模型。"""
    return [
        {
            "type": "function",
            "function": {
                "name": "search_literature",
                "description": "在已入库论文中做混合检索（Dense + BM25），返回带页码与 bbox 的原文片段",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "top_k": {"type": "integer", "default": 8},
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "paper_outline",
                "description": "读取论文标题树",
                "parameters": {"type": "object", "properties": {"paper_id": {"type": "string"}}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "read_page",
                "description": "读取指定页原文",
                "parameters": {
                    "type": "object",
                    "properties": {"paper_id": {"type": "string"}, "page": {"type": "integer"}},
                    "required": ["paper_id", "page"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "citation_graph",
                "description": "构建引用图谱并计算 PageRank / 共被引，识别基石文献",
                "parameters": {
                    "type": "object",
                    "properties": {"paper_ids": {"type": "array", "items": {"type": "string"}}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "future_work",
                "description": "提炼并去重论文中的 Future Work / 局限性",
                "parameters": {
                    "type": "object",
                    "properties": {"paper_ids": {"type": "array", "items": {"type": "string"}}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "compare_versions",
                "description": "识别同源版本（v1/v7）并给出差异摘要",
                "parameters": {
                    "type": "object",
                    "properties": {"paper_ids": {"type": "array", "items": {"type": "string"}}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "table_to_diagram",
                "description": "把论文中的表格转换为 Mermaid 或 TikZ 图表",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "paper_id": {"type": "string"},
                        "block_id": {"type": "string"},
                        "target": {"type": "string", "enum": ["mermaid", "tikz"]},
                    },
                    "required": ["paper_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "translate_range",
                "description": "将指定页范围的原文翻译为目标语言，用于逐段对照阅读（任意两种支持语言互译）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "paper_id": {"type": "string"},
                        "page_from": {"type": "integer"},
                        "page_to": {"type": "integer"},
                        "target_lang": {
                            "type": "string",
                            "enum": ["zh", "en", "ja", "ko", "th", "yue", "it"],
                            "description": "目标语言：zh 中文 / en 英文 / ja 日文 / ko 韩文 / th 泰文 / yue 粤语 / it 意大利语",
                            "default": "zh",
                        },
                    },
                    "required": ["paper_id"],
                },
            },
        },
    ]


ToolCallable = Callable[..., Any]
