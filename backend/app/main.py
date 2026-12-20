"""PaperLoom 后端入口。

启动：``uvicorn app.main:app --reload --port 8000``
文档：http://localhost:8000/docs
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import chat, export, insights, online, papers
from app.api.deps import get_library
from app.config import settings
from app.schemas import HealthResponse

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s | %(message)s")
logger = logging.getLogger(__name__)

FRONTEND_OUT = Path(__file__).resolve().parents[2] / "frontend" / "out"


@asynccontextmanager
async def lifespan(app: FastAPI):
    library = get_library()
    logger.info(
        "PaperLoom 启动 | LLM=%s(%s) | Embedding=%s | 已加载论文 %d 篇",
        settings.llm_model,
        settings.llm_mode,
        library.embedder.active_mode,
        len(library.papers),
    )
    yield


app = FastAPI(
    title="PaperLoom 学术阅读 Agent",
    version=settings.version,
    description=(
        "面向 AI4S 的科研文献智能体：多模态 PDF 解析、混合检索抗幻觉 RAG、"
        "引用图谱基石文献挖掘、版本去重、中英对照联动阅读。"
    ),
    lifespan=lifespan,
)

origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(papers.router)
app.include_router(chat.router)
app.include_router(insights.router)
app.include_router(export.router)
app.include_router(online.router)


@app.get("/api/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    library = get_library()
    return HealthResponse(
        status="ok",
        version=settings.version,
        llm_mode=settings.llm_mode,
        llm_model=settings.llm_model if settings.llm_live else "offline-extractive",
        embedding_mode=library.embedder.active_mode,
        papers=len(library.papers),
    )


@app.get("/")
async def root() -> JSONResponse:
    return JSONResponse(
        {
            "name": settings.app_name,
            "version": settings.version,
            "docs": "/docs",
            "health": "/api/health",
            "frontend": "http://localhost:3000（开发）或 /app（生产构建后）",
        }
    )


if FRONTEND_OUT.exists():
    app.mount("/app", StaticFiles(directory=FRONTEND_OUT, html=True), name="frontend")

    @app.get("/app/{path:path}")
    async def spa_fallback(path: str) -> FileResponse:
        return FileResponse(FRONTEND_OUT / "index.html")
