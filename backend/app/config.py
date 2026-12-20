"""全局配置。

所有敏感信息（API Key）只允许通过环境变量注入，仓库中仅保留 ``.env.example``。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """运行期配置，可通过环境变量或 .env 覆盖。"""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "PaperLoom"
    version: str = "0.1.0"
    data_dir: Path = Path("data")
    pdf_dir: Path = Path("pdf")
    cors_origins: str = "*"

    # ---- LLM（OpenAI 兼容协议：DeepSeek / Qwen / OpenAI / vLLM 均可） ----
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"
    llm_temperature: float = 0.2
    llm_max_tokens: int = 1800
    llm_timeout: float = 120.0

    # ---- Embedding（未配置时自动降级为离线哈希向量，保证零依赖可跑） ----
    embedding_mode: str = "auto"  # auto | api | hash
    embedding_model: str = "BAAI/bge-m3"
    embedding_base_url: str = ""
    embedding_api_key: str = ""
    hash_embedding_dim: int = 512

    # ---- 检索 ----
    top_k_dense: int = 24
    top_k_sparse: int = 24
    top_k_final: int = 8
    rrf_k: int = 60
    enable_rerank: bool = True
    # 证据支撑度门限：查询实词在原文中的显式覆盖率低于该值时按「无证据」拒答，
    # 防止检索永远返回 top-k 导致超纲问题被无关片段"有据可依"地作答。
    min_evidence_support: float = 0.5

    # ---- 解析与渲染 ----
    chunk_target_chars: int = 700
    chunk_overlap_chars: int = 120
    render_dpi: int = 150
    max_upload_mb: int = 200

    @property
    def llm_live(self) -> bool:
        """是否具备真实大模型能力。"""
        return bool(self.llm_api_key.strip())

    @property
    def llm_mode(self) -> str:
        return "live" if self.llm_live else "mock"

    @property
    def embedding_mode_resolved(self) -> str:
        mode = self.embedding_mode.strip().lower()
        if mode == "hash":
            return "hash"
        if mode == "api":
            return "api"
        return "api" if (self.embedding_api_key.strip() or self.llm_api_key.strip()) else "hash"

    @property
    def papers_root(self) -> Path:
        return self.data_dir / "papers"

    @property
    def pdf_root(self) -> Path:
        """测试用例目录：优先用配置路径，否则回退到仓库根目录的 pdf/。"""
        if self.pdf_dir.exists() and any(self.pdf_dir.glob("*.pdf")):
            return self.pdf_dir
        fallback = Path(__file__).resolve().parents[2] / "pdf"
        if fallback.exists() and any(fallback.glob("*.pdf")):
            return fallback
        return self.pdf_dir


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.papers_root.mkdir(parents=True, exist_ok=True)
    return settings


settings = get_settings()
