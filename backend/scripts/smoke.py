"""后端离线自检：解析 → 入库 → 检索 → Agent 流式 → 图谱/去重/Future Work/图表。

不联网、不消耗 API 额度：
    python scripts/smoke.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.api.deps import get_library  # noqa: E402
from app.core.agent.runtime import run_agent  # noqa: E402
from app.core.graph import build_graph, deduplicate, extract_future_work  # noqa: E402
from app.core.parser import parse_pdf  # noqa: E402
from app.core.visualize import parse_table, to_mermaid, to_tikz  # noqa: E402

PDF_DIR = BACKEND.parent / "pdf"


def section(title: str) -> None:
    print(f"\n{'=' * 12} {title} {'=' * 12}")


def check_parser() -> None:
    section("1. PDF 解析")
    v1 = PDF_DIR / "mutation_guided_tp_v1.pdf"
    parsed = parse_pdf(v1, "pap_probe_v1")
    blocks = parsed.blocks
    kinds: dict[str, int] = {}
    for block in blocks:
        kinds[block["type"]] = kinds.get(block["type"], 0) + 1
    print(f"标题: {parsed.title}")
    print(f"页数: {parsed.page_count} | 双栏: {parsed.two_column} | 扫描件: {parsed.scanned}")
    print(f"块类型分布: {kinds}")
    print(f"标题树 {len(parsed.outline)} 节点，前 8 个：")
    for node in parsed.outline[:8]:
        print(f"  {'  ' * (node['level'] - 1)}L{node['level']} {node['title']} (p.{node['page']})")
    print(f"参考文献: {len(parsed.references)} 条；正文引用锚点: {len(parsed.mentions)} 个")
    if parsed.references:
        print(f"  首条: {parsed.references[0]['title']}")

    scanned = parse_pdf(PDF_DIR / "mutation_guided_tp_v1_img.pdf", "pap_probe_img")
    print(f"扫描件识别: scanned={scanned.scanned} | 告警={scanned.warnings}")

    v7 = parse_pdf(PDF_DIR / "mutation_guided_tp_v7.pdf", "pap_probe_v7")
    out1 = {n["title"] for n in parsed.outline}
    out7 = {n["title"] for n in v7.outline}
    print(f"v7 新增章节: {sorted(out7 - out1)}")


async def check_pipeline() -> None:
    section("2. 入库与混合检索")
    library = get_library()
    for name in ("mutation_guided_tp_v1.pdf", "mutation_guided_tp_v7.pdf"):
        meta = await library.ingest(PDF_DIR / name)
        print(f"入库 {meta.title[:48]} | chunks={meta.chunk_count} | refs={meta.reference_count}")
    ids = [m.paper_id for m in library.list_meta()]
    sources = await library.search("哪篇论文在 Defects4J 上报告了 mutation score？", top_k=4)
    for src in sources:
        print(
            f"  p.{src.page} score={src.score:.4f} path={' > '.join(src.heading_path)[:40]} | {src.quote[:70]}"
        )

    section("3. Agent 流式事件")
    question = "哪篇论文在 Defects4J 上报告了 mutation score？给出页码，并画出论文里的表格。"
    final = {}
    async for kind, payload in run_agent(question, ids, [], library, mode="agent"):
        if kind == "plan":
            print(f"[plan/{payload['planner']}] " + " | ".join(s["title"] for s in payload["steps"]))
        elif kind == "step":
            print(f"[step/{payload['status']}] {payload.get('detail', '')[:90]}")
        elif kind == "artifact":
            print(f"[artifact] {payload['kind']}\n{payload['content'][:180]}")
        elif kind == "sources":
            print(f"[sources] {len(payload['sources'])} 条")
        elif kind == "final":
            final = payload
    print("\n最终回答（前 400 字）：\n" + final.get("answer", "")[:400])
    print("\nGuardrails:", final.get("guardrails"))

    section("4. 图谱 / 去重 / Future Work / 表格转图表")
    graph = build_graph(library, ids)
    print(f"图谱: {len(graph.nodes)} 节点 / {len(graph.edges)} 边")
    for node in graph.nodes[:5]:
        print(
            f"  {node.kind:9s} {node.role:12s} pr={node.score:.4f} cities={node.citations} {node.label[:50]}"
        )
    for line in graph.insights:
        print("  ·", line)

    dedup = await deduplicate(library, ids)
    for group in dedup.groups:
        print(f"去重组: 主版本={group.canonical.title[:40]}")
        for dup in group.duplicates:
            print(f"  副本 {dup.title[:40]} sim={dup.similarity} diffs={dup.diff_summary}")

    fw = await extract_future_work(library, ids)
    print(f"Future Work: {len(fw.items)} 条 / {len(fw.clusters)} 簇")
    for item in fw.items[:3]:
        print(f"  [p.{item.page}] {item.text[:100]}")

    record = library.get(ids[0])
    table_block = next((b for b in record.parsed.blocks if b["type"] == "table"), None)
    if table_block:
        rows = parse_table(table_block)
        print("表格行数:", len(rows), "| 首行:", rows[0])
        print("--- Mermaid ---\n" + to_mermaid(rows))
        print("--- TikZ ---\n" + to_tikz(rows)[:200])


async def main() -> None:
    check_parser()
    await check_pipeline()


if __name__ == "__main__":
    asyncio.run(main())
