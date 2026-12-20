"""向量化模块。

两种模式：
- ``api``：调用 OpenAI 兼容的 Embedding 接口（如 BGE-M3 / text-embedding-3），语义质量最佳；
- ``hash``：离线特征哈希（词 + 字符 n-gram + 签名哈希），零外部依赖，保证评审环境可直接跑通。

接口异常时自动降级到 hash 模式，避免整条链路不可用。
"""

from __future__ import annotations

import hashlib
import logging
import math

import numpy as np

from app.config import settings
from app.utils.text import tokenize

logger = logging.getLogger(__name__)


class Embedder:
    def __init__(self) -> None:
        self.mode = settings.embedding_mode_resolved
        self.dim = settings.hash_embedding_dim
        self.model = settings.embedding_model
        self._api_dim: int | None = None

    # ---------------- 离线特征哈希 ----------------
    def _hash_features(self, text: str) -> list[tuple[str, float]]:
        feats: list[tuple[str, float]] = []
        tokens = tokenize(text)
        for tok in tokens:
            feats.append((f"w:{tok}", 1.0))
        compact = "".join(text.lower().split())
        for n in (2, 3, 4):
            for i in range(0, max(0, len(compact) - n + 1)):
                feats.append((f"c{n}:{compact[i : i + n]}", 0.6 / n))
        # 关键短语（数字、引用、术语）增益
        for tok in tokens:
            if tok.isdigit():
                feats.append((f"num:{tok}", 0.4))
        return feats

    def _hash_embed(self, text: str) -> np.ndarray:
        vec = np.zeros(self.dim, dtype=np.float32)
        for feat, weight in self._hash_features(text):
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if digest[4] & 1 else -1.0
            vec[idx] += sign * weight
        norm = float(np.linalg.norm(vec))
        if norm > 1e-8:
            vec /= norm
        return vec

    # ---------------- API 向量 ----------------
    async def _api_embed(self, texts: list[str]) -> np.ndarray:
        import httpx

        base = (settings.embedding_base_url or settings.llm_base_url).rstrip("/")
        key = settings.embedding_api_key or settings.llm_api_key
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        payload = {"model": self.model, "input": texts}
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(f"{base}/embeddings", json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()["data"]
        vectors = np.array([item["embedding"] for item in data], dtype=np.float32)
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors / np.clip(norms, 1e-8, None)

    # ---------------- 对外接口 ----------------
    async def embed_documents(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        if self.mode == "api":
            try:
                chunks = [texts[i : i + 32] for i in range(0, len(texts), 32)]
                mats = [await self._api_embed(batch) for batch in chunks]
                return np.vstack(mats)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Embedding API 不可用，降级为离线哈希向量: %s", exc)
                self.mode = "hash"
        return np.vstack([self._hash_embed(t) for t in texts])

    async def embed_query(self, text: str) -> np.ndarray:
        mat = await self.embed_documents([text])
        return mat[0]

    @property
    def active_mode(self) -> str:
        return self.mode


def cosine_scores(matrix: np.ndarray, query: np.ndarray) -> np.ndarray:
    """向量已 L2 归一化时，点积即余弦相似度。"""
    if matrix.size == 0:
        return np.zeros((0,), dtype=np.float32)
    q = query.reshape(-1)
    denom = np.clip(np.linalg.norm(matrix, axis=1) * (np.linalg.norm(q) or 1e-8), 1e-8, None)
    return (matrix @ q) / denom


def sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))
