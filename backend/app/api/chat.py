"""Agent 对话接口（Server-Sent Events 流式）。"""

from __future__ import annotations

import json

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.api.deps import get_library
from app.core.agent.runtime import run_agent
from app.schemas import ChatRequest

router = APIRouter(prefix="/api/chat", tags=["chat"])

SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


@router.post("/stream")
async def chat_stream(payload: ChatRequest) -> StreamingResponse:
    """事件类型：plan / step / artifact / sources / token / final / error。"""

    async def event_generator():
        try:
            async for kind, data in run_agent(
                question=payload.question,
                paper_ids=payload.paper_ids,
                history=payload.history,
                library=get_library(),
                mode=payload.mode,
                top_k=payload.top_k,
            ):
                payload_text = json.dumps(data, ensure_ascii=False)
                yield f"event: {kind}\ndata: {payload_text}\n\n"
        except Exception as exc:  # noqa: BLE001 - 流式接口必须把异常转成事件
            yield f"event: error\ndata: {json.dumps({'message': str(exc)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream", headers=SSE_HEADERS)
