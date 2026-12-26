"""文献综述接口：选多篇论文 + 主题 → 带引用溯源的结构化综述。"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import get_library
from app.core.review import generate_review
from app.schemas import ReviewRequest, ReviewResponse

router = APIRouter(prefix="/api", tags=["review"])


@router.post("/review", response_model=ReviewResponse)
async def create_review(payload: ReviewRequest) -> ReviewResponse:
    library = get_library()
    return await generate_review(library, payload.paper_ids, payload.topic)
