"""API 数据模型（Pydantic）。

前后端共享同一套字段语义，前端 types.ts 与之逐字段对齐。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

BlockType = Literal[
    "heading",
    "paragraph",
    "abstract",
    "formula",
    "table",
    "figure",
    "caption",
    "reference",
    "page_number",
    "footer",
]


class BBox(BaseModel):
    """PDF 坐标（单位：pt，原点左上角），用于溯源高亮与双语对齐。"""

    x0: float
    y0: float
    x1: float
    y1: float


class Block(BaseModel):
    id: str
    type: BlockType
    page: int
    text: str
    bbox: list[float]
    level: int | None = None
    column: int | None = None
    font_size: float | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class OutlineNode(BaseModel):
    id: str
    title: str
    level: int
    page: int
    block_id: str
    y: float


class PageInfo(BaseModel):
    page: int
    width: float
    height: float
    two_column: bool
    scanned: bool
    blocks: list[Block]


class ReferenceEntry(BaseModel):
    key: str
    index: int | None = None
    raw: str
    title: str | None = None
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    arxiv_id: str | None = None


class CitationMention(BaseModel):
    """正文中的引用锚点：页码 + bbox，支撑「一键无损跳转」。"""

    key: str
    page: int
    bbox: list[float]
    text: str


class PaperMeta(BaseModel):
    paper_id: str
    title: str
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    arxiv_id: str | None = None
    abstract: str = ""
    page_count: int
    scanned: bool
    ocr: bool = False
    two_column: bool
    outline: list[OutlineNode] = Field(default_factory=list)
    created_at: str
    size_bytes: int = 0
    chunk_count: int = 0
    reference_count: int = 0
    file_url: str = ""
    warnings: list[str] = Field(default_factory=list)


class Source(BaseModel):
    """溯源结果：回答中的每个论断都必须能落到 chunk → page → bbox。"""

    chunk_id: str
    paper_id: str
    paper_title: str
    page: int
    page_end: int
    bbox: list[float]
    quote: str
    score: float
    retriever: Literal["dense", "sparse", "hybrid", "rerank", "page"] = "hybrid"
    heading_path: list[str] = Field(default_factory=list)


class ClaimCheck(BaseModel):
    """逐句证据核验结果：每条论断对应的支撑状态与原位证据。"""

    id: int
    claim: str
    status: Literal["supported", "weak", "unsupported", "contradicted"]
    score: float = 0.0
    source_index: int | None = None
    page: int | None = None
    paper_title: str | None = None
    evidence: str = ""
    reason: str = ""
    cited: list[int] = Field(default_factory=list)


class VerifySummary(BaseModel):
    total: int = 0
    supported: int = 0
    weak: int = 0
    unsupported: int = 0
    contradicted: int = 0


class VerifyRequest(BaseModel):
    answer: str
    sources: list[Source] = Field(default_factory=list)
    max_claims: int = 10


class VerifyResponse(BaseModel):
    claims: list[ClaimCheck] = Field(default_factory=list)
    summary: VerifySummary = Field(default_factory=VerifySummary)
    mode: Literal["llm", "lexical"] = "lexical"


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    question: str
    paper_ids: list[str] = Field(default_factory=list)
    history: list[ChatMessage] = Field(default_factory=list)
    mode: Literal["rag", "agent"] = "agent"
    top_k: int = 8


class PlanStep(BaseModel):
    id: str
    title: str
    tool: str | None = None
    status: Literal["pending", "running", "done", "skipped", "error"] = "pending"
    detail: str = ""


class GraphNode(BaseModel):
    id: str
    label: str
    kind: Literal["seed", "reference", "external"] = "seed"
    score: float = 0.0
    betweenness: float = 0.0
    citations: int = 0
    year: int | None = None
    paper_id: str | None = None
    role: str = ""


class GraphEdge(BaseModel):
    source: str
    target: str
    kind: Literal["cites", "similar"] = "cites"
    weight: float = 1.0


class GraphResponse(BaseModel):
    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
    metric: str = "pagerank"
    seeds: list[str] = Field(default_factory=list)
    insights: list[str] = Field(default_factory=list)


class DuplicateMember(BaseModel):
    paper_id: str
    title: str
    similarity: float
    page_count: int
    year: int | None = None
    arxiv_id: str | None = None
    diff_summary: list[str] = Field(default_factory=list)


class DedupGroup(BaseModel):
    canonical: DuplicateMember
    duplicates: list[DuplicateMember] = Field(default_factory=list)
    reason: str = ""


class DedupResponse(BaseModel):
    groups: list[DedupGroup] = Field(default_factory=list)
    scanned: int = 0


class FutureWorkItem(BaseModel):
    text: str
    paper_id: str
    paper_title: str
    page: int
    quote: str
    cluster: str = ""
    dedup_key: str = ""
    merged_from: list[str] = Field(default_factory=list)


class FutureWorkResponse(BaseModel):
    items: list[FutureWorkItem] = Field(default_factory=list)
    clusters: dict[str, list[str]] = Field(default_factory=dict)


class TranslateRequest(BaseModel):
    page_from: int = 1
    page_to: int = 2
    target_lang: Literal["zh", "en", "ja", "ko", "th", "yue", "it"] = "zh"


class TranslatedParagraph(BaseModel):
    block_id: str
    page: int
    bbox: list[float]
    src: str
    dst: str
    cached: bool = False


class TranslateResponse(BaseModel):
    paragraphs: list[TranslatedParagraph] = Field(default_factory=list)
    mode: Literal["live", "mock"] = "mock"
    target_lang: str = "zh"
    source_lang: str = "en"


class VisualizeRequest(BaseModel):
    paper_id: str
    block_id: str | None = None
    table_index: int | None = None
    target: Literal["mermaid", "tikz"] = "mermaid"


class VisualizeResponse(BaseModel):
    target: str
    content: str
    source_table: str = ""


class ExportRequest(BaseModel):
    paper_ids: list[str]
    format: Literal["md", "pdf"] = "md"


class HealthResponse(BaseModel):
    status: str
    version: str
    llm_mode: str
    llm_model: str
    embedding_mode: str
    papers: int
