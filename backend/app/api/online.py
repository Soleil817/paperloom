"""在线论文平台接入：arXiv 检索/导入与 OpenAlex 引用扩充。"""

from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.api.deps import get_library
from app.core.online import (
    arxiv_doi,
    arxiv_metadata,
    download_arxiv_pdf,
    enrich_references,
    search_arxiv,
)
from app.schemas import PaperMeta
from app.utils.text import stable_id

router = APIRouter(prefix="/api/online", tags=["online"])


class OnlinePaper(BaseModel):
    arxiv_id: str
    title: str
    authors: list[str]
    year: int | None = None
    abstract: str
    pdf_url: str


class OpenAlexReference(BaseModel):
    title: str
    year: int | None = None
    cited_by_count: int | None = None
    doi: str = ""


class OpenAlexEnrichment(BaseModel):
    available: bool
    reason: str | None = None
    doi: str | None = None
    cited_by_count: int | None = None
    referenced_works_count: int | None = None
    top_references: list[OpenAlexReference] = []


@router.get("/search", response_model=list[OnlinePaper])
async def search_online(
    q: str = Query(min_length=2, description="检索词"), limit: int = 8
) -> list[OnlinePaper]:
    try:
        items = await search_arxiv(q, limit)
    except Exception as exc:  # noqa: BLE001 - 上游失败统一转为 502
        raise HTTPException(status_code=502, detail=f"arXiv 检索失败：{exc}") from exc
    return [
        OnlinePaper(
            arxiv_id=item.arxiv_id,
            title=item.title,
            authors=item.authors,
            year=item.year,
            abstract=item.abstract,
            pdf_url=item.pdf_url,
        )
        for item in items
    ]


@router.post("/import", response_model=PaperMeta)
async def import_online(
    arxiv_id: str = Query(min_length=4, description="arXiv 编号，如 2401.01234"),
) -> PaperMeta:
    library = get_library()
    with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
        tmp_path = Path(tmp.name)
    try:
        size = await download_arxiv_pdf(arxiv_id, tmp_path)
        paper_id = stable_id("pap", f"arxiv:{arxiv_id}", size)
        existing = library.get(paper_id)
        if existing:
            return existing.meta
        try:
            info = await arxiv_metadata(arxiv_id)
        except Exception:  # noqa: BLE001 - 题录失败不阻断入库
            info = None
        return await library.ingest(
            tmp_path,
            paper_id=paper_id,
            title_override=info.title if info else None,
            authors_override=info.authors if info else None,
            year_override=info.year if info else None,
        )
    except Exception as exc:  # noqa: BLE001 - 下载/解析失败统一提示
        raise HTTPException(status_code=502, detail=f"导入失败：{exc}") from exc
    finally:
        tmp_path.unlink(missing_ok=True)


@router.get("/{paper_id}/openalex", response_model=OpenAlexEnrichment)
async def openalex_enrichment(paper_id: str) -> OpenAlexEnrichment:
    record = get_library().get(paper_id)
    if not record:
        raise HTTPException(status_code=404, detail="论文不存在")
    doi = arxiv_doi(record.meta.arxiv_id) if record.meta.arxiv_id else ""
    if not doi:
        return OpenAlexEnrichment(
            available=False, reason="该论文缺少 arXiv 编号 / DOI，无法在 OpenAlex 中定位"
        )
    try:
        payload = await enrich_references(doi)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"OpenAlex 查询失败：{exc}") from exc
    return OpenAlexEnrichment(**payload)
