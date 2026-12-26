"""论文笔记接口：按篇 / 按页的用户批注 CRUD。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.api.deps import get_library
from app.core import notes as notes_store
from app.schemas import Note, NoteCreate, NoteUpdate

router = APIRouter(prefix="/api/papers", tags=["notes"])


@router.get("/{paper_id}/notes", response_model=list[Note])
async def list_notes(paper_id: str) -> list[Note]:
    library = get_library()
    if library.get(paper_id) is None:
        raise HTTPException(status_code=404, detail="论文不存在")
    return notes_store.list_notes(paper_id)


@router.post("/{paper_id}/notes", response_model=Note)
async def create_note(paper_id: str, payload: NoteCreate) -> Note:
    library = get_library()
    if library.get(paper_id) is None:
        raise HTTPException(status_code=404, detail="论文不存在")
    if not payload.text.strip():
        raise HTTPException(status_code=400, detail="笔记内容不能为空")
    return notes_store.create_note(paper_id, payload.page, payload.text, payload.quote)


@router.put("/{paper_id}/notes/{note_id}", response_model=Note)
async def update_note(paper_id: str, note_id: str, payload: NoteUpdate) -> Note:
    updated = notes_store.update_note(
        paper_id, note_id, page=payload.page, text=payload.text, quote=payload.quote
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="笔记不存在")
    return updated


@router.delete("/{paper_id}/notes/{note_id}")
async def delete_note(paper_id: str, note_id: str) -> dict[str, str]:
    if not notes_store.delete_note(paper_id, note_id):
        raise HTTPException(status_code=404, detail="笔记不存在")
    return {"deleted": note_id}
