"""全局术语本：跨论文共享的术语对照表，服务汉译英强制对齐。

存储位置：``data/terminology.json``，不触碰任何论文解析产物。
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.config import settings
from app.schemas import Term

_lock = threading.Lock()


def _terms_path() -> Path:
    return settings.data_dir / "terminology.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def list_terms() -> list[Term]:
    path = _terms_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    terms: list[Term] = []
    for item in data if isinstance(data, list) else []:
        try:
            terms.append(Term.model_validate(item))
        except Exception:
            continue
    return terms


def create_term(zh: str, en: str, note: str = "") -> Term:
    term = Term(id=uuid.uuid4().hex[:12], zh=zh, en=en, note=note or "", created_at=_now())
    with _lock:
        terms = list_terms()
        terms.append(term)
        _save(terms)
    return term


def update_term(term_id: str, **fields: object) -> Term | None:
    with _lock:
        terms = list_terms()
        for i, existing in enumerate(terms):
            if existing.id == term_id:
                data = existing.model_dump()
                for key, value in fields.items():
                    if value is not None and key in data:
                        data[key] = value
                updated = Term.model_validate(data)
                terms[i] = updated
                _save(terms)
                return updated
        return None


def delete_term(term_id: str) -> bool:
    with _lock:
        terms = list_terms()
        new_terms = [t for t in terms if t.id != term_id]
        if len(new_terms) == len(terms):
            return False
        _save(new_terms)
        return True


def import_terms(items: list[tuple[str, str]]) -> int:
    """批量导入（去重），返回新增条数。供旧版 localStorage 术语表迁移使用。"""
    with _lock:
        terms = list_terms()
        existing = {(t.zh.strip(), t.en.strip()) for t in terms}
        added = 0
        for zh, en in items:
            key = (zh.strip(), en.strip())
            if not key[0] or not key[1] or key in existing:
                continue
            existing.add(key)
            terms.append(Term(id=uuid.uuid4().hex[:12], zh=key[0], en=key[1], created_at=_now()))
            added += 1
        if added:
            _save(terms)
        return added


def _save(terms: list[Term]) -> None:
    path = _terms_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps([t.model_dump() for t in terms], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
