"""科研洞察接口：引用图谱 / 版本去重 / Future Work / 表格转图表 / 报告导出。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.api.deps import get_library
from app.core.graph import build_graph, deduplicate, extract_future_work
from app.core.verify import verify_answer
from app.core.visualize import parse_table, to_mermaid, to_tikz
from app.schemas import (
    DedupResponse,
    FutureWorkResponse,
    GraphResponse,
    VerifyRequest,
    VerifyResponse,
    VisualizeRequest,
    VisualizeResponse,
)

router = APIRouter(prefix="/api", tags=["insights"])


def _split_ids(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [item for item in raw.split(",") if item.strip()]


@router.get("/graph", response_model=GraphResponse)
async def graph(
    paper_ids: str | None = Query(default=None, description="逗号分隔；为空则用全部论文"),
    metric: str = Query(default="pagerank"),
) -> GraphResponse:
    library = get_library()
    ids = _split_ids(paper_ids) or [m.paper_id for m in library.list_meta()]
    return build_graph(library, ids, metric=metric)


@router.post("/dedup", response_model=DedupResponse)
async def dedup(payload: dict) -> DedupResponse:
    library = get_library()
    ids = payload.get("paper_ids") or [m.paper_id for m in library.list_meta()]
    return await deduplicate(library, ids)


@router.post("/future-work", response_model=FutureWorkResponse)
async def future_work(payload: dict) -> FutureWorkResponse:
    library = get_library()
    ids = payload.get("paper_ids") or [m.paper_id for m in library.list_meta()]
    return await extract_future_work(library, ids)


@router.post("/verify", response_model=VerifyResponse)
async def verify(payload: VerifyRequest) -> VerifyResponse:
    """逐句核验：把回答拆成论断，逐条给出原文支撑状态。"""
    return await verify_answer(payload.answer, payload.sources, max_claims=payload.max_claims)


@router.post("/visualize", response_model=VisualizeResponse)
async def visualize(payload: VisualizeRequest) -> VisualizeResponse:
    library = get_library()
    record = library.get(payload.paper_id)
    if not record:
        raise HTTPException(status_code=404, detail="论文不存在")
    block = library.find_block(payload.paper_id, payload.block_id) if payload.block_id else None
    if block is None or block.get("type") != "table":
        tables = [b for b in record.parsed.blocks if b.get("type") == "table"]
        index = payload.table_index or 0
        block = tables[index] if len(tables) > index else None
    if block is None:
        raise HTTPException(status_code=404, detail="未检测到表格")
    rows = parse_table(block)
    content = (
        to_tikz(rows, record.meta.title) if payload.target == "tikz" else to_mermaid(rows, record.meta.title)
    )
    return VisualizeResponse(
        target=payload.target,
        content=content,
        source_table=block.get("text", ""),
    )
