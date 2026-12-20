"""重新解析已入库论文：解析器升级后同步旧缓存（保留现有题录信息）。"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.library import Library  # noqa: E402


async def main() -> None:
    library = Library()
    library.load_from_disk()
    for paper_id, record in list(library.papers.items()):
        if record.path is None or not record.path.exists():
            print("跳过（缺少 PDF）", paper_id)
            continue
        meta = record.meta
        await library.ingest(
            record.path,
            paper_id=paper_id,
            title_override=meta.title,
            authors_override=meta.authors or None,
            year_override=meta.year,
        )
        figures = sum(1 for b in library.papers[paper_id].parsed.blocks if b["type"] == "figure")
        print(f"已重解析 {paper_id} 图表块 {figures} 个 :: {meta.title[:40]}")


asyncio.run(main())
