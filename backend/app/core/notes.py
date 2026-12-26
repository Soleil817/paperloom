"""论文笔记：按篇存储的用户批注（按页），独立于解析产物。

存储位置：``data/papers/<paper_id>/notes.json``，不触碰 parsed.json / chunks.json。
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.config import settings
from app.schemas import Note

_lock = threading.Lock()


def _notes_path(paper_id: str) -> Path:
    return settings.papers_root / paper_id / "notes.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def list_notes(paper_id: str) -> list[Note]:
    path = _notes_path(paper_id)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    notes: list[Note] = []
    for item in data if isinstance(data, list) else []:
        try:
            notes.append(Note.model_validate(item))
        except Exception:
            # 单条损坏不影响其余笔记
            continue
    notes.sort(key=lambda n: (n.page, n.created_at))
    return notes


def create_note(paper_id: str, page: int, text: str, quote: str = "") -> Note:
    note = Note(
        id=uuid.uuid4().hex[:12],
        paper_id=paper_id,
        page=max(1, int(page)),
        text=text,
        quote=quote or "",
        created_at=_now(),
        updated_at=_now(),
    )
    with _lock:
        notes = list_notes(paper_id)
        notes.append(note)
        _save(paper_id, notes)
    return note


def update_note(paper_id: str, note_id: str, **fields: object) -> Note | None:
    with _lock:
        notes = list_notes(paper_id)
        for i, existing in enumerate(notes):
            if existing.id == note_id:
                data = existing.model_dump()
                for key, value in fields.items():
                    if value is not None and key in data:
                        data[key] = value
                data["updated_at"] = _now()
                updated = Note.model_validate(data)
                notes[i] = updated
                _save(paper_id, notes)
                return updated
        return None


def delete_note(paper_id: str, note_id: str) -> bool:
    with _lock:
        notes = list_notes(paper_id)
        new_notes = [n for n in notes if n.id != note_id]
        if len(new_notes) == len(notes):
            return False
        _save(paper_id, new_notes)
        return True


def _save(paper_id: str, notes: list[Note]) -> None:
    path = _notes_path(paper_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps([n.model_dump() for n in notes], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
