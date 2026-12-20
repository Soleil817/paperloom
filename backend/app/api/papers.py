"""论文管理接口：上传 / 本地批量导入 / 解析结果 / 页面渲染 / 翻译。"""

from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response

from app.api.deps import get_library
from app.config import settings
from app.core.parser import render_page_crop_png, render_page_png
from app.core.translate import translate_pages
from app.schemas import PageInfo, PaperMeta, TranslateRequest, TranslateResponse
from app.utils.text import stable_id

router = APIRouter(prefix="/api/papers", tags=["papers"])


@router.get("", response_model=list[PaperMeta])
async def list_papers() -> list[PaperMeta]:
    return get_library().list_meta()


@router.post("", response_model=PaperMeta)
async def upload_paper(file: UploadFile = File(...)) -> PaperMeta:
    library = get_library()
    suffix = Path(file.filename or "paper.pdf").suffix.lower()
    if suffix != ".pdf":
        raise HTTPException(status_code=400, detail="仅支持 PDF 文件")
    data = await file.read()
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"文件超过 {settings.max_upload_mb}MB 限制")
    paper_id = stable_id("pap", file.filename, len(data))
    if library.get(paper_id):
        return library.get(paper_id).meta
    with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
        tmp.write(data)
        tmp_path = Path(tmp.name)
    try:
        return await library.ingest(tmp_path, paper_id=paper_id)
    finally:
        tmp_path.unlink(missing_ok=True)


@router.post("/import-local", response_model=list[PaperMeta])
async def import_local(
    folder: str | None = Query(default=None, description="PDF 目录，默认 pdf/"),
) -> list[PaperMeta]:
    """批量导入赛题预置的 pdf/ 目录测试用例（幂等）。"""
    library = get_library()
    base = Path(folder) if folder else settings.pdf_root
    if not base.exists():
        raise HTTPException(status_code=404, detail=f"目录不存在: {base}")
    results: list[PaperMeta] = []
    for pdf in sorted(base.glob("*.pdf")):
        paper_id = stable_id("pap", pdf.name, pdf.stat().st_size)
        existing = library.get(paper_id)
        if existing:
            results.append(existing.meta)
            continue
        results.append(await library.ingest(pdf, paper_id=paper_id))
    return results


@router.get("/{paper_id}", response_model=PaperMeta)
async def get_paper(paper_id: str) -> PaperMeta:
    record = get_library().get(paper_id)
    if not record:
        raise HTTPException(status_code=404, detail="论文不存在")
    return record.meta


@router.delete("/{paper_id}")
async def delete_paper(paper_id: str) -> dict:
    if not get_library().remove(paper_id):
        raise HTTPException(status_code=404, detail="论文不存在")
    return {"deleted": paper_id}


@router.get("/{paper_id}/file")
async def download_pdf(paper_id: str) -> FileResponse:
    record = get_library().get(paper_id)
    if not record or not record.path or not record.path.exists():
        raise HTTPException(status_code=404, detail="PDF 不存在")
    return FileResponse(record.path, media_type="application/pdf", filename=f"{paper_id}.pdf")


@router.get("/{paper_id}/pages/{page}", response_model=PageInfo)
async def get_page(paper_id: str, page: int) -> PageInfo:
    record = get_library().get(paper_id)
    if not record:
        raise HTTPException(status_code=404, detail="论文不存在")
    for info in record.parsed.pages:
        if info["page"] == page:
            return PageInfo(**info)
    raise HTTPException(status_code=404, detail=f"页码超出范围: {page}")


@router.get("/{paper_id}/pages/{page}/image")
async def get_page_image(paper_id: str, page: int, dpi: int = 150) -> Response:
    record = get_library().get(paper_id)
    if not record or not record.path:
        raise HTTPException(status_code=404, detail="论文不存在")
    png = render_page_png(record.path, page, dpi=max(72, min(dpi, 300)))
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


@router.get("/{paper_id}/pages/{page}/crop")
async def get_page_crop(
    paper_id: str,
    page: int,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    dpi: int = 1200,
) -> Response:
    record = get_library().get(paper_id)
    if not record or not record.path:
        raise HTTPException(status_code=404, detail="论文不存在")
    png = render_page_crop_png(record.path, page, (x0, y0, x1, y1), dpi=dpi)
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


@router.get("/{paper_id}/outline")
async def get_outline(paper_id: str) -> dict:
    record = get_library().get(paper_id)
    if not record:
        raise HTTPException(status_code=404, detail="论文不存在")
    return {"outline": [n.model_dump() for n in record.meta.outline]}


@router.get("/{paper_id}/references")
async def get_references(paper_id: str) -> dict:
    record = get_library().get(paper_id)
    if not record:
        raise HTTPException(status_code=404, detail="论文不存在")
    return {
        "references": record.parsed.references,
        "mentions": record.parsed.mentions[:500],
    }


@router.post("/{paper_id}/translate", response_model=TranslateResponse)
async def translate(paper_id: str, payload: TranslateRequest) -> TranslateResponse:
    library = get_library()
    if not library.get(paper_id):
        raise HTTPException(status_code=404, detail="论文不存在")
    paragraphs, mode, target_lang, source_lang = await translate_pages(
        library, paper_id, payload.page_from, payload.page_to, payload.target_lang
    )
    return TranslateResponse(
        paragraphs=paragraphs,
        mode=mode,
        target_lang=target_lang,
        source_lang=source_lang,
    )
