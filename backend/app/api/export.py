"""Markdown / HTML 报告导出（可直接浏览器打印为 PDF）。"""

from __future__ import annotations

import html

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse

from app.api.deps import get_library

router = APIRouter(prefix="/api/export", tags=["export"])

HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>{title}</title>
<style>
body{{font-family:"Source Han Serif SC","Songti SC",Georgia,serif;max-width:820px;margin:48px auto;padding:0 24px;line-height:1.8;color:#1b1b1f}}
h1{{font-size:26px;border-bottom:2px solid #1b1b1f;padding-bottom:8px}}
h2{{font-size:18px;margin-top:28px}} code{{background:#f3f3f6;padding:1px 5px;border-radius:4px}}
.meta{{color:#666;font-size:13px}} blockquote{{border-left:3px solid #ccc;margin:12px 0;padding-left:12px;color:#555}}
</style></head><body>{body}</body></html>"""


@router.get("/{paper_id}", response_class=PlainTextResponse)
async def export_paper(paper_id: str, format: str = "md") -> PlainTextResponse:
    record = get_library().get(paper_id)
    if not record:
        raise HTTPException(status_code=404, detail="论文不存在")
    meta = record.meta
    lines = [
        f"# {meta.title}",
        "",
        f"> 作者：{', '.join(meta.authors) or '未知'} ｜ 年份：{meta.year or '未知'} ｜ 页数：{meta.page_count} "
        f"｜ arXiv：{meta.arxiv_id or '—'}",
        "",
        "## 摘要",
        "",
        meta.abstract or "（未解析到摘要）",
        "",
        "## 结构大纲",
        "",
    ]
    for node in meta.outline:
        lines.append(f"{'  ' * (node.level - 1)}- {node.title} (p.{node.page})")
    refs = record.parsed.references
    if refs:
        lines += ["", f"## 参考文献（前 {min(len(refs), 30)} 条）", ""]
        for ref in refs[:30]:
            lines.append(f"{ref.get('index')}. {ref.get('raw', '')[:220]}")
    markdown = "\n".join(lines)

    if format == "html":
        body = _markdown_to_html(markdown)
        return PlainTextResponse(
            HTML_TEMPLATE.format(title=html.escape(meta.title), body=body), media_type="text/html"
        )
    return PlainTextResponse(markdown, media_type="text/markdown")


def _markdown_to_html(markdown: str) -> str:
    """极简 Markdown 渲染：标题、引用、列表、段落（避免引入额外依赖）。"""
    out: list[str] = []
    for line in markdown.splitlines():
        text = html.escape(line)
        if line.startswith("### "):
            out.append(f"<h3>{text[4:]}</h3>")
        elif line.startswith("## "):
            out.append(f"<h2>{text[3:]}</h2>")
        elif line.startswith("# "):
            out.append(f"<h1>{text[2:]}</h1>")
        elif line.startswith("> "):
            out.append(f"<blockquote>{text[2:]}</blockquote>")
        elif line.strip().startswith("- "):
            out.append(f"<li>{text.strip()[2:]}</li>")
        elif line.strip():
            out.append(f"<p>{text}</p>")
    return "\n".join(out)
