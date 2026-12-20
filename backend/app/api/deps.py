"""共享运行时依赖（进程内论文库单例）。"""

from __future__ import annotations

from app.core.library import Library

_library: Library | None = None


def get_library() -> Library:
    global _library
    if _library is None:
        _library = Library()
        _library.load_from_disk()
    return _library
