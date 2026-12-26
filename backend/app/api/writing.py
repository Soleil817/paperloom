"""汉译英学术写作接口：中文 → 多风格学术英文。"""

from __future__ import annotations

from fastapi import APIRouter

from app.core.writing import translate_writing
from app.schemas import WritingRequest, WritingResponse

router = APIRouter(prefix="/api", tags=["writing"])


@router.post("/writing/translate", response_model=WritingResponse)
async def writing_translate(payload: WritingRequest) -> WritingResponse:
    return await translate_writing(
        payload.text,
        styles=payload.styles,
        terminology=[t.model_dump() for t in payload.terminology],
        field=payload.field,
    )
