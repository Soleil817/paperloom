"""国赛官方测试用例验收脚本。

覆盖赛题 3.5 明确的兼容项：
1. 1706.03762v1.pdf vs v7.pdf 版本去重与差异摘要；
2. 1706.03762v1_img.pdf 扫描件 OCR 解析；
3. long_rlbook 500+ 页长篇书籍加载；
4. 20+ 节点引用图谱构建；
5. CSV → Mermaid / TikZ 图表转换。

用法（在 backend 目录下执行，需先启动后端）::

    .venv/Scripts/python.exe scripts/verify_official_cases.py

输出：``eval/official_cases.md`` 与终端逐项 PASS/FAIL。
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
EVAL_DIR = ROOT / "eval"
BASE = "http://localhost:8000/api"
CSV_SAMPLE = "模型,准确率,召回率\nGNN,0.842,0.791\nBERT,0.887,0.834\nGPT-4o,0.913,0.876"


def md_table(rows: list[tuple[str, str, str, str]]) -> str:
    lines = ["| 测试项 | 结果 | 耗时 | 证据摘要 |", "|---|---|---|---|"]
    for name, status, elapsed, detail in rows:
        lines.append(f"| {name} | {status} | {elapsed} | {detail} |")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="官方测试用例验收")
    parser.add_argument("--base", default=BASE, help="后端 API 地址")
    parser.add_argument("--out", default=str(EVAL_DIR / "official_cases.md"))
    args = parser.parse_args()
    API = args.base.rstrip("/")

    client = httpx.Client(timeout=120)
    rows: list[tuple[str, str, str, str]] = []
    failures: list[str] = []

    papers = client.get(f"{API}/papers").json()
    ids = [p["paper_id"] for p in papers]

    # 1. Attention 版本去重（官方 1706.03762v1 vs v7）
    started = time.perf_counter()
    dedup = client.post(f"{API}/dedup", json={"paper_ids": ids}).json()
    elapsed = time.perf_counter() - started
    attn_group = None
    mtp_group = None
    def group_versions(group: dict | None) -> list[dict]:
        if not group:
            return []
        return [group.get("canonical") or {}] + list(group.get("duplicates") or [])

    def version_summaries(group: dict | None) -> list[str]:
        out: list[str] = []
        for version in group_versions(group):
            out.extend(str(item) for item in (version.get("diff_summary") or []))
        return out

    for group in dedup.get("groups", []):
        versions = group_versions(group)
        titles = " ".join(v.get("title", "") for v in versions)
        if "Attention Is All You Need" in titles and len(versions) >= 2:
            attn_group = group
        if "Mutation-Guided Test Prioritization" in titles and len(versions) >= 2:
            mtp_group = group
    attn_summaries = version_summaries(attn_group)
    ok = attn_group is not None and bool(attn_summaries)
    if not ok:
        failures.append("Attention 版本去重")
    attn_ids = [v["paper_id"] for v in group_versions(attn_group)]
    has_ocr_variant = any("OCR" in str(v.get("title", "")) for v in group_versions(attn_group))
    detail = (
        f"聚类 {len(attn_ids)} 个版本（含扫描 OCR 版={has_ocr_variant}），"
        f"差异摘要：{'；'.join(attn_summaries)[:90]}"
    )
    rows.append(("版本去重 1706.03762 v1/v7（含扫描版归并）", "PASS" if ok else "FAIL", f"{elapsed:.2f}s", detail))

    mtp_ok = mtp_group is not None
    if not mtp_ok:
        failures.append("Mutation-Guided 版本去重")
    rows.append(
        (
            "版本去重 mutation_guided_tp v1/v7",
            "PASS" if mtp_ok else "FAIL",
            f"{elapsed:.2f}s",
            f"版本 {[v['paper_id'] for v in group_versions(mtp_group)]}",
        )
    )

    # 2. 扫描件 OCR 解析（1706.03762v1_img.pdf）
    started = time.perf_counter()
    scan = next((p for p in papers if p.get("scanned") and "Attention" in p.get("title", "")), None)
    if scan:
        page = client.get(f"{API}/papers/{scan['paper_id']}/pages/2").json()
        text = " ".join(b.get("text", "") for b in page.get("blocks", []))
        ocr_ok = len(page.get("blocks", [])) >= 5 and len(text) >= 300 and "attention" in text.lower()
        detail = f"{scan['paper_id']} 第 2 页 {len(page.get('blocks', []))} 块 / {len(text)} 字符；片段：{text[:70]}…"
    else:
        ocr_ok = False
        detail = "未找到扫描版 Attention 论文"
    elapsed = time.perf_counter() - started
    if not ocr_ok:
        failures.append("扫描件 OCR 解析")
    rows.append(("扫描件 OCR 解析 1706.03762v1_img", "PASS" if ocr_ok else "FAIL", f"{elapsed:.2f}s", detail))

    # 3. 500+ 页长篇书籍
    started = time.perf_counter()
    book = next((p for p in papers if p.get("page_count", 0) >= 500), None)
    if book:
        page = client.get(f"{API}/papers/{book['paper_id']}/pages/103").json()
        long_ok = len(page.get("blocks", [])) >= 5
        detail = f"{book['paper_id']} 共 {book['page_count']} 页；第 103 页 {len(page.get('blocks', []))} 块；章节：{page.get('chapter_title') or page.get('section') or '第 103 页可读'}"
    else:
        long_ok = False
        detail = "未找到 500+ 页长篇书籍"
    elapsed = time.perf_counter() - started
    if not long_ok:
        failures.append("长篇书籍加载")
    rows.append(("500+ 页长篇书籍加载（long_rlbook）", "PASS" if long_ok else "FAIL", f"{elapsed:.2f}s", detail))

    # 4. 引用图谱（20+ 节点）
    started = time.perf_counter()
    graph = client.get(f"{API}/graph", params={"paper_ids": ",".join(ids)}).json()
    elapsed = time.perf_counter() - started
    nodes = len(graph.get("nodes", []))
    edges = len(graph.get("edges", []))
    graph_ok = nodes >= 20 and edges >= 20
    if not graph_ok:
        failures.append("引用图谱")
    insights = graph.get("insights") or {}
    rows.append(
        (
            "引用图谱构建（20+ 节点）",
            "PASS" if graph_ok else "FAIL",
            f"{elapsed:.2f}s",
            f"{len(papers)} 篇论文生成 {nodes} 节点 / {edges} 边；PageRank 洞察 {len(insights.get('seminal') or []) if isinstance(insights, dict) else len(insights)} 项",
        )
    )

    # 5. CSV → Mermaid / TikZ
    started = time.perf_counter()
    mmd = client.post(
        f"{API}/visualize/csv", json={"csv_text": CSV_SAMPLE, "target": "mermaid", "title": "模型准确率对比"}
    ).json().get("content", "")
    tex = client.post(
        f"{API}/visualize/csv", json={"csv_text": CSV_SAMPLE, "target": "tikz", "title": "模型准确率对比"}
    ).json().get("content", "")
    elapsed = time.perf_counter() - started
    vis_ok = mmd.startswith("xychart-beta") and "bar [0.842, 0.887, 0.913]" in mmd and r"\begin{axis}" in tex
    if not vis_ok:
        failures.append("CSV 转图表")
    rows.append(
        (
            "CSV → Mermaid / TikZ",
            "PASS" if vis_ok else "FAIL",
            f"{elapsed:.2f}s",
            f"Mermaid `xychart-beta` {len(mmd)} 字符；TikZ `pgfplots` {len(tex)} 字符",
        )
    )

    passed = sum(1 for _, status, _, _ in rows if status == "PASS")
    title = f"# 国赛官方测试用例验收记录\n\n- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}\n- 结果：{passed}/{len(rows)} 通过\n\n"
    markdown = title + md_table(rows) + "\n\n> 本记录由 `backend/scripts/verify_official_cases.py` 自动生成，可随技术文档与演示视频一并提交。\n"
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(markdown, encoding="utf-8")
    print(markdown)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
