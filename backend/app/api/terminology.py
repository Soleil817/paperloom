"""全局术语本接口：跨论文共享的术语对照表 CRUD + 批量导入。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.core import terminology as term_store
from app.schemas import Term, TermCreate, TermImportRequest, TermUpdate

router = APIRouter(prefix="/api/terminology", tags=["terminology"])


@router.get("", response_model=list[Term])
async def list_terms() -> list[Term]:
    return term_store.list_terms()


@router.post("", response_model=Term)
async def create_term(payload: TermCreate) -> Term:
    if not payload.zh.strip() or not payload.en.strip():
        raise HTTPException(status_code=400, detail="中英文都不能为空")
    return term_store.create_term(payload.zh.strip(), payload.en.strip(), payload.note)


@router.post("/import")
async def import_terms(payload: TermImportRequest) -> dict[str, int]:
    pairs = [(t.zh, t.en) for t in payload.items]
    added = term_store.import_terms(pairs)
    return {"added": added}


@router.put("/{term_id}", response_model=Term)
async def update_term(term_id: str, payload: TermUpdate) -> Term:
    updated = term_store.update_term(term_id, zh=payload.zh, en=payload.en, note=payload.note)
    if updated is None:
        raise HTTPException(status_code=404, detail="术语不存在")
    return updated


@router.delete("/{term_id}")
async def delete_term(term_id: str) -> dict[str, str]:
    if not term_store.delete_term(term_id):
        raise HTTPException(status_code=404, detail="术语不存在")
    return {"deleted": term_id}
