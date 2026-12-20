"""论文库与混合检索。

- 存储：``data/papers/<paper_id>/``（meta / 解析结果 / chunks / 向量 / 原 PDF）；
- 检索：Dense（向量）+ Sparse（BM25）双路召回 → RRF 融合 → 轻量重排（可替换为 bge-reranker）；
- 溯源：每条结果都带 chunk_id → 页码 → bbox，前端可原位高亮。
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from app.config import settings
from app.core.chunker import build_chunks
from app.core.embeddings import Embedder, cosine_scores
from app.core.llm import get_llm
from app.core.parser import ParsedDoc, parse_pdf, rebuild_mention_anchors
from app.core.units import refine_block_units
from app.schemas import PaperMeta, Source
from app.utils.text import (
    BM25Index,
    has_cjk,
    normalize_title,
    split_sentences,
    stable_id,
    tokenize,
)

logger = logging.getLogger(__name__)

# 参考文献章节不是正文证据，检索时降权，避免条目与标题重名而挤占真实片段。
_REFERENCE_HEADINGS = {"references", "reference", "bibliography", "参考文献"}
# 单章节最多贡献的片段数，保证多章节论文的证据覆盖。
_SECTION_CAP = 2

# 问题意图 → 检索补充词：中文提问在英文论文上缺信号，按意图补一组英文锚词。
_INTENT_TERMS = {
    "contribution": "we propose we present we introduce contributions novelty abstract introduction",
    "experiment": "experiments evaluation results dataset datasets baselines metrics setup ablation",
}

# 意图 → 必须被召回覆盖的章节特征，避免证据全挤在一个章节。
_COVERAGE_PATTERNS = {
    "contribution": ("introduction", "abstract", "we propose", "we present"),
    "experiment": ("experiment", "evaluation", "results", "dataset"),
}


def _question_intents(question: str) -> set[str]:
    """粗粒度识别问题意图，用于检索补充词与章节覆盖。"""
    lowered = question.lower()
    intents: set[str] = set()
    if any(k in question for k in ("贡献", "创新", "主要工作", "核心工作", "亮点")) or any(
        k in lowered for k in ("contribution", "novelty", "propose")
    ):
        intents.add("contribution")
    if any(k in question for k in ("实验", "评估", "结果", "数据集", "指标", "设置")) or any(
        k in lowered for k in ("experiment", "evaluation", "result", "dataset", "setup", "ablation")
    ):
        intents.add("experiment")
    return intents


@dataclass
class PaperRecord:
    meta: PaperMeta
    parsed: ParsedDoc
    chunks: list[dict] = field(default_factory=list)
    vectors: np.ndarray | None = None
    path: Path | None = None


class Library:
    """进程内论文库；数据落盘，重启自动恢复。"""

    def __init__(self) -> None:
        self.papers: dict[str, PaperRecord] = {}
        self.embedder = Embedder()
        self._bm25: BM25Index | None = None
        self._chunk_index: list[tuple[str, int]] = []  # (paper_id, chunk_idx)
        self._lock = asyncio.Lock()
        self._query_cache: dict[str, str] = {}  # 中文查询 → 英文检索词

    # ------------------------------------------------------------------ 读取
    def load_from_disk(self) -> None:
        root = settings.papers_root
        if not root.exists():
            return
        for paper_dir in sorted(root.iterdir()):
            if not paper_dir.is_dir():
                continue
            try:
                self._load_paper_dir(paper_dir)
            except Exception as exc:  # noqa: BLE001
                logger.warning("跳过损坏的论文目录 %s: %s", paper_dir, exc)
        self._fill_missing_outlines()
        self._rebuild_index()

    def _fill_missing_outlines(self) -> None:
        """扫描件/版式异常时没有标题树：复用同名文本层副本的大纲，保证「大纲」可跳转。"""
        for record in self.papers.values():
            if record.parsed.outline:
                continue
            outline = self._sibling_outline(record.meta.title, record.meta.page_count, record.meta.paper_id)
            if outline is None:
                continue
            record.parsed.outline = outline
            record.meta.outline = outline[:400]  # 接口返回的是 meta.outline，需同步
            note = "未识别到标题树，已复用同名文本层版本的大纲"
            if note not in record.parsed.warnings:
                record.parsed.warnings.append(note)

    def _sibling_outline(self, title: str, page_count: int, exclude: str | None = None) -> list[dict] | None:
        """按标题找同名的有文本层副本，返回其大纲副本（优先页数相同的）。"""
        key = normalize_title(title)
        if not key:
            return None
        candidates = [
            record
            for record in self.papers.values()
            if record.meta.paper_id != exclude
            and record.parsed.outline
            and normalize_title(record.meta.title) == key
        ]
        sibling = next(
            (item for item in candidates if item.meta.page_count == page_count),
            candidates[0] if candidates else None,
        )
        return [dict(node) for node in sibling.parsed.outline] if sibling else None

    def _load_paper_dir(self, paper_dir: Path) -> None:
        meta_file = paper_dir / "meta.json"
        parsed_file = paper_dir / "parsed.json"
        chunks_file = paper_dir / "chunks.json"
        if not (meta_file.exists() and parsed_file.exists() and chunks_file.exists()):
            return
        meta = PaperMeta.model_validate_json(meta_file.read_text(encoding="utf-8"))
        parsed_data = json.loads(parsed_file.read_text(encoding="utf-8"))
        parsed_data.pop("ocr", None)  # 兼容旧缓存里多余的 ocr 字段
        parsed = ParsedDoc(**parsed_data)
        chunks = json.loads(chunks_file.read_text(encoding="utf-8"))
        chunks = _repair_chunk_overlaps(chunks)
        meta.chunk_count = len(chunks)
        vectors = None
        vec_file = paper_dir / "vectors.npy"
        if vec_file.exists():
            vectors = np.load(vec_file)
        pdf_file = paper_dir / "source.pdf"
        # 旧缓存整段 bbox 收窄为 [12] 标记，并按新逻辑重算锚点（同段多次引用各自定位）
        parsed.mentions = rebuild_mention_anchors(pdf_file, parsed.blocks, parsed.mentions)
        self.papers[meta.paper_id] = PaperRecord(
            meta=meta,
            parsed=parsed,
            chunks=chunks,
            vectors=vectors,
            path=pdf_file if pdf_file.exists() else None,
        )

    # ------------------------------------------------------------------ 写入
    async def ingest(
        self,
        pdf_path: Path,
        paper_id: str | None = None,
        title_override: str | None = None,
        authors_override: list[str] | None = None,
        year_override: int | None = None,
    ) -> PaperMeta:
        """完整入库流程：解析 → 分块 → 向量化 → 落盘 → 重建索引。"""
        async with self._lock:
            pdf_path = Path(pdf_path)
            paper_id = paper_id or stable_id("pap", pdf_path.name, pdf_path.stat().st_size)
            paper_dir = settings.papers_root / paper_id
            paper_dir.mkdir(parents=True, exist_ok=True)
            target = paper_dir / "source.pdf"
            if pdf_path.resolve() != target.resolve():
                shutil.copy2(pdf_path, target)

            parsed = parse_pdf(target, paper_id)
            # 在线导入时用平台元数据覆盖 PDF 解析结果，避免 arXiv 水印/排版干扰
            if title_override:
                parsed.title = title_override.strip()
            if authors_override:
                parsed.authors = authors_override
            if year_override:
                parsed.year = year_override
            # 扫描件等无文本层场景，标题回退为文件名，避免列表出现 Untitled
            if not parsed.title or parsed.title.strip().lower() in ("untitled", ""):
                parsed.title = pdf_path.stem.replace("_", " ")
            # 规则拿不准的板块边界交给模型复核；失败自动回落到规则结果
            await refine_block_units(parsed)
            # 扫描件没有标题树时，复用同名文本层副本的大纲，让「大纲」仍然可用
            if not parsed.outline:
                sibling_outline = self._sibling_outline(parsed.title, parsed.page_count, paper_id)
                if sibling_outline:
                    parsed.outline = sibling_outline
                    parsed.warnings.append("未识别到标题树，已复用同名文本层版本的大纲")
            chunks = build_chunks(
                parsed.blocks,
                paper_id=paper_id,
                title=parsed.title,
                target_chars=settings.chunk_target_chars,
                overlap_chars=settings.chunk_overlap_chars,
            )
            vectors = await self.embedder.embed_documents([c["text"] for c in chunks])

            meta = PaperMeta(
                paper_id=paper_id,
                title=parsed.title,
                authors=parsed.authors,
                year=parsed.year,
                arxiv_id=parsed.arxiv_id,
                abstract=parsed.abstract,
                page_count=parsed.page_count,
                scanned=parsed.scanned,
                ocr=parsed.ocr_pages > 0,
                two_column=parsed.two_column,
                outline=parsed.outline[:400],
                created_at=datetime.now(UTC).isoformat(timespec="seconds"),
                size_bytes=target.stat().st_size,
                chunk_count=len(chunks),
                reference_count=len(parsed.references),
                file_url=f"/api/papers/{paper_id}/file",
                warnings=parsed.warnings,
            )

            (paper_dir / "meta.json").write_text(meta.model_dump_json(indent=2), encoding="utf-8")
            (paper_dir / "parsed.json").write_text(
                json.dumps(
                    {
                        "paper_id": parsed.paper_id,
                        "title": parsed.title,
                        "authors": parsed.authors,
                        "year": parsed.year,
                        "arxiv_id": parsed.arxiv_id,
                        "abstract": parsed.abstract,
                        "page_count": parsed.page_count,
                        "scanned": parsed.scanned,
                        "two_column": parsed.two_column,
                        "outline": parsed.outline,
                        "pages": parsed.pages,
                        "blocks": parsed.blocks,
                        "references": parsed.references,
                        "mentions": parsed.mentions,
                        "warnings": parsed.warnings,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (paper_dir / "chunks.json").write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")
            np.save(paper_dir / "vectors.npy", vectors)

            self.papers[paper_id] = PaperRecord(
                meta=meta, parsed=parsed, chunks=chunks, vectors=vectors, path=target
            )
            self._rebuild_index()
            return meta

    def remove(self, paper_id: str) -> bool:
        record = self.papers.pop(paper_id, None)
        if not record:
            return False
        paper_dir = settings.papers_root / paper_id
        if paper_dir.exists():
            shutil.rmtree(paper_dir, ignore_errors=True)
        self._rebuild_index()
        return True

    # ------------------------------------------------------------------ 索引
    def _rebuild_index(self) -> None:
        self._chunk_index = []
        all_tokens: list[list[str]] = []
        for paper_id, record in self.papers.items():
            for idx, chunk in enumerate(record.chunks):
                self._chunk_index.append((paper_id, idx))
                all_tokens.append(tokenize(chunk["text"]))
        self._bm25 = BM25Index().build(all_tokens) if all_tokens else None

    def _vectors(self) -> np.ndarray:
        mats = [r.vectors for r in self.papers.values() if r.vectors is not None and len(r.chunks)]
        if not mats:
            return np.zeros((0, self.embedder.dim), dtype=np.float32)
        return np.vstack(mats)

    # ------------------------------------------------------------------ 检索
    async def search(
        self,
        query: str,
        paper_ids: list[str] | None = None,
        top_k: int | None = None,
    ) -> list[Source]:
        """混合检索 + RRF 融合 + 轻量重排，返回带溯源信息的来源列表。

        中文提问与英文论文之间存在语言鸿沟：hash 向量与 BM25 都只能做字面匹配，
        因此纯中文查询先扩展为英文检索词；同时剔除论文标题词，避免标题复述型
        片段（摘要首句、参考文献条目）挤占真实证据。
        """
        if not self._chunk_index:
            return []
        top_k = top_k or settings.top_k_final
        paper_set = set(paper_ids or self.papers.keys())
        candidates = [i for i, (pid, _) in enumerate(self._chunk_index) if pid in paper_set]
        if not candidates:
            return []

        query_text = await self._localize_query(query, paper_set)
        quote_query = query_text
        intents = _question_intents(query)
        intent_terms = " ".join(_INTENT_TERMS[kind] for kind in sorted(intents))
        if intent_terms:
            query_text = f"{query_text} {intent_terms}"
        title_tokens = self._title_tokens(paper_set)
        query_tokens = set(tokenize(query_text))
        focused = query_tokens - title_tokens
        if focused:
            query_tokens = focused
        sparse_tokens = [t for t in tokenize(query_text) if t not in title_tokens] or tokenize(query_text)

        query_vec = await self.embedder.embed_query(query_text)
        dense_all = cosine_scores(self._vectors(), query_vec)
        ensure = np.zeros(len(self._chunk_index), dtype=np.float32)
        for i, val in enumerate(dense_all[: len(self._chunk_index)]):
            ensure[i] = val
        dense_scores = ensure

        sparse_scores = np.zeros(len(self._chunk_index), dtype=np.float32)
        if self._bm25 is not None:
            bm = self._bm25.score(sparse_tokens)
            for i, val in enumerate(bm[: len(self._chunk_index)]):
                sparse_scores[i] = val

        dense_rank = _rank_map(dense_scores, candidates)
        sparse_rank = _rank_map(sparse_scores, candidates)
        k = settings.rrf_k
        fused: dict[int, float] = {}
        for idx in candidates:
            score = 0.0
            if idx in dense_rank:
                score += 1.0 / (k + dense_rank[idx])
            if idx in sparse_rank:
                score += 1.0 / (k + sparse_rank[idx])
            fused[idx] = score

        shortlist = sorted(fused.items(), key=lambda kv: kv[1], reverse=True)[: max(top_k * 4, 20)]
        reranked: list[tuple[int, float]] = []
        for idx, base in shortlist:
            paper_id, chunk_idx = self._chunk_index[idx]
            chunk = self.papers[paper_id].chunks[chunk_idx]
            chunk_tokens = set(tokenize(chunk["text"]))
            overlap = len(query_tokens & chunk_tokens) / max(1, len(query_tokens))
            heading_tokens = set(tokenize(" ".join(chunk.get("heading_path", []))))
            heading_boost = 0.06 if query_tokens & heading_tokens else 0.0
            rerank_score = 0.62 * _norm(base, fused) + 0.32 * overlap + heading_boost
            root = (chunk.get("heading_path") or [""])[0].lower()
            if root in _REFERENCE_HEADINGS:
                rerank_score -= 0.15  # 参考文献条目与标题重名，容易虚高
            reranked.append((idx, rerank_score))
        reranked.sort(key=lambda kv: kv[1], reverse=True)

        # 章节限流：同一章节最多 _SECTION_CAP 条，保证证据覆盖到实验等关键章节。
        per_section: dict[str, int] = {}
        picked: list[int] = []
        for idx, _score in reranked:
            paper_id, chunk_idx = self._chunk_index[idx]
            heading = self.papers[paper_id].chunks[chunk_idx].get("heading_path") or []
            root = heading[0] if heading else "（无章节）"
            if per_section.get(root, 0) >= _SECTION_CAP:
                continue
            per_section[root] = per_section.get(root, 0) + 1
            picked.append(idx)
        score_by_idx = dict(reranked)

        def _root_of(idx: int) -> str:
            pid, chunk_idx = self._chunk_index[idx]
            heading = self.papers[pid].chunks[chunk_idx].get("heading_path") or []
            return " ".join(str(item) for item in heading).lower()

        def _chunk_text(idx: int) -> str:
            pid, chunk_idx = self._chunk_index[idx]
            return self.papers[pid].chunks[chunk_idx]["text"].lower()

        # 章节覆盖：问题意图对应的章节必须至少有一条证据，避免「贡献/实验」缺席而误判不可回答。
        for kind in sorted(intents):
            patterns = _COVERAGE_PATTERNS[kind]
            if any(any(pat in _root_of(idx) for pat in patterns) for idx in picked):
                continue
            best_idx = next(
                (idx for idx, _ in reranked if any(pat in _root_of(idx) for pat in patterns)), None
            )
            if best_idx is None:
                best_idx = next(
                    (idx for idx, _ in reranked if any(pat in _chunk_text(idx) for pat in patterns)),
                    None,
                )
            if best_idx is None and kind == "contribution":
                firsts = [idx for idx in candidates if self._chunk_index[idx][1] < 2]
                if firsts:
                    best_idx = max(firsts, key=lambda i: score_by_idx.get(i, 0.0))
            if best_idx is not None and best_idx not in picked:
                picked.insert(0, best_idx)

        picked_set = set(picked)
        order = picked + [idx for idx, _ in reranked if idx not in picked_set]

        sources: list[Source] = []
        seen_text: set[str] = set()
        for idx in order:
            paper_id, chunk_idx = self._chunk_index[idx]
            chunk = self.papers[paper_id].chunks[chunk_idx]
            fingerprint = chunk["text"][:120]
            if fingerprint in seen_text:
                continue
            seen_text.add(fingerprint)
            quote = best_quote(chunk_body(chunk), quote_query)[:600]
            sources.append(
                Source(
                    chunk_id=chunk["chunk_id"],
                    paper_id=paper_id,
                    paper_title=self.papers[paper_id].meta.title,
                    page=chunk["page"],
                    page_end=chunk["page_end"],
                    bbox=self.anchor_bbox(paper_id, chunk, quote),
                    quote=quote,
                    score=round(float(score_by_idx[idx]), 4),
                    retriever="hybrid",
                    heading_path=chunk.get("heading_path", []),
                )
            )
            if len(sources) >= top_k:
                break
        return sources

    def anchor_bbox(self, paper_id: str, chunk: dict, quote: str) -> list[float]:
        """引用锚点：定位 quote 实际所在段落，避免只高亮一句或落到行内公式碎片。"""
        record = self.papers.get(paper_id)
        head = "".join(quote.split())[:24]
        if record and head:
            pages = {chunk["page"], chunk.get("page_end", chunk["page"])}
            for info in record.parsed.pages:
                if info["page"] not in pages:
                    continue
                blocks = info["blocks"]
                for idx, block in enumerate(blocks):
                    text = "".join(str(block.get("text") or "").split())
                    if head in text:
                        return _paragraph_bbox(blocks, idx)
        boxes = [box for box in (chunk.get("bboxes") or [])[:4] if len(box) == 4]
        if boxes:
            widest = max(boxes, key=lambda box: (box[2] - box[0]) * (box[3] - box[1]))
            return [round(float(v), 2) for v in widest]
        return chunk["bbox"]

    def _title_tokens(self, paper_set: set[str]) -> set[str]:
        """范围内论文标题词：问题复述标题不构成检索信号。"""
        tokens: set[str] = set()
        for paper_id in paper_set:
            record = self.papers.get(paper_id)
            if record:
                tokens |= set(tokenize(record.meta.title))
        return tokens

    async def _localize_query(self, query: str, paper_set: set[str]) -> str:
        """纯中文问题扩展为英文检索词，弥补 hash 向量与 BM25 的跨语言缺口。"""
        if not has_cjk(query):
            return query
        if any(tok.isascii() and tok.isalpha() for tok in tokenize(query)):
            return query
        cached = self._query_cache.get(query)
        if cached:
            return cached
        llm = get_llm()
        if not llm.live:
            return query
        scope = "、".join(self.papers[pid].meta.title for pid in paper_set if pid in self.papers) or "（未知）"
        try:
            raw = await llm.complete(
                [
                    {
                        "role": "system",
                        "content": "你是学术检索助手，把中文问题转写为英文检索关键词。",
                    },
                    {
                        "role": "user",
                        "content": (
                            "把下面的问题转成 5-12 个英文检索关键词，保留领域术语，"
                            "只输出关键词，用空格分隔，不要解释。\n"
                            f"论文：{scope}\n问题：{query}"
                        ),
                    },
                ],
                temperature=0.0,
            )
        except Exception as exc:  # noqa: BLE001 - 扩展失败时退回原查询
            logger.warning("中文查询扩展失败，使用原查询: %s", exc)
            return query
        expanded = raw.strip().splitlines()[0].strip().strip('"') if raw.strip() else ""
        if not any(tok.isascii() and tok.isalpha() for tok in tokenize(expanded)):
            return query
        if len(self._query_cache) < 128:
            self._query_cache[query] = expanded
        return expanded

    # ------------------------------------------------------------------ 工具
    def get(self, paper_id: str) -> PaperRecord | None:
        return self.papers.get(paper_id)

    def list_meta(self) -> list[PaperMeta]:
        return sorted(
            [r.meta for r in self.papers.values()],
            key=lambda m: m.created_at,
            reverse=True,
        )

    def chunks(self, paper_id: str) -> list[dict]:
        record = self.papers.get(paper_id)
        return record.chunks if record else []

    def find_block(self, paper_id: str, block_id: str) -> dict | None:
        record = self.papers.get(paper_id)
        if not record:
            return None
        for block in record.parsed.blocks:
            if block["id"] == block_id:
                return block
        return None

    def pages_text(self, paper_id: str, page_from: int, page_to: int) -> str:
        record = self.papers.get(paper_id)
        if not record:
            return ""
        texts = []
        for page in record.parsed.pages:
            if page_from <= page["page"] <= page_to:
                for block in page["blocks"]:
                    if block.get("text") and block.get("type") != "footer":
                        texts.append(block["text"])
        return "\n".join(texts)


def _repair_chunk_overlaps(chunks: list[dict]) -> list[dict]:
    """旧缓存兼容：早期重叠片段是按字符截断的，且会产生「只有重叠片段」的幽灵片。

    幽灵片与上一 chunk 尾部完全重复，会让相邻来源摘录雷同、高亮重合，直接剔除；
    其余 chunk 回填 overlap_chars，并把 bbox 修正到第一个真实块上。
    """
    kept: list[dict] = []
    for chunk in chunks:
        block_ids = chunk.get("block_ids") or []
        if block_ids and all(str(bid).startswith("ovl") for bid in block_ids):
            continue  # 仅有重叠片段的幽灵片
        kept.append(chunk)

    for prev, cur in zip(kept, kept[1:], strict=False):
        if cur.get("overlap_chars"):
            continue
        tail = str(prev.get("text") or "")[-200:]
        overlap = 0
        for size in range(len(tail), 19, -1):
            if str(cur.get("text") or "").startswith(tail[-size:]):
                overlap = size
                break
        if not overlap:
            continue
        cur["overlap_chars"] = overlap
        boxes = cur.get("bboxes") or []
        if len(boxes) > 1:
            cur["bbox"] = boxes[1]
            cur["bboxes"] = boxes[1:]
    return kept


_PARAGRAPH_TYPES = {"paragraph", "abstract", "caption"}


def _paragraph_bbox(blocks: list[dict], idx: int) -> list[float]:
    """把锚点从单句扩展为整段：合并同栏、行距连续的正文块。"""
    base = blocks[idx].get("bbox")
    if not base:
        return [0, 0, 0, 0]
    if blocks[idx].get("type") not in _PARAGRAPH_TYPES:
        return [round(float(v), 2) for v in base]
    x0, y0, x1, y1 = (float(v) for v in base)
    width = max(1.0, x1 - x0)
    merged = 1
    for step in (-1, 1):
        i = idx + step
        while 0 <= i < len(blocks) and merged < 12:
            block = blocks[i]
            box = block.get("bbox")
            if block.get("type") not in _PARAGRAPH_TYPES or not box:
                break
            bx0, by0, bx1, by1 = (float(v) for v in box)
            if min(x1, bx1) - max(x0, bx0) < 0.6 * width:
                break
            gap = (y0 - by1) if step < 0 else (by0 - y1)
            if gap < -2 or gap > 14:  # 行距连续才合并，跨段/跨栏就停
                break
            x0, y0 = min(x0, bx0), min(y0, by0)
            x1, y1 = max(x1, bx1), max(y1, by1)
            merged += 1
            i += step
    return [round(v, 2) for v in (x0, y0, x1, y1)]


def chunk_body(chunk: dict) -> str:
    """chunk 正文：去掉开头的上一 chunk 尾部重叠，避免引用摘录重复。"""
    text = str(chunk.get("text") or "")
    overlap = int(chunk.get("overlap_chars") or 0)
    body = text[overlap:] if overlap and overlap < len(text) else text
    return body.strip() or text


def _rank_map(scores: np.ndarray, candidates: list[int]) -> dict[int, int]:
    filtered = [(i, float(scores[i])) for i in candidates if scores[i] > 0]
    filtered.sort(key=lambda kv: kv[1], reverse=True)
    return {idx: rank + 1 for rank, (idx, _) in enumerate(filtered)}


def _norm(value: float, table: dict[int, float]) -> float:
    if not table:
        return 0.0
    max_v = max(table.values())
    return value / max_v if max_v > 0 else 0.0


def best_quote(text: str, query: str, limit: int = 400) -> str:
    """选与问题最相关的句子窗口作为引用片段，提升溯源可读性。

    跳过公式符号等碎片句（如单独一个 “√”），否则摘录与高亮锚点
    都会落到毫无信息量的行内小块上。
    """
    sentences = [s.strip() for s in split_sentences(text) if s.strip()]
    if not sentences:
        return text[:limit]
    candidates = [s for s in sentences if len(s) >= 20] or sentences
    query_tokens = set(tokenize(query))
    scored: list[tuple[int, float]] = []
    for i, sent in enumerate(candidates):
        toks = set(tokenize(sent))
        overlap = len(query_tokens & toks) / max(1, len(query_tokens))
        scored.append((i, overlap + min(len(sent), 200) / 200 * 0.1))
    scored.sort(key=lambda kv: kv[1], reverse=True)
    start = scored[0][0]
    quote = candidates[start]
    i = start + 1
    while i < len(candidates) and len(quote) + len(candidates[i]) < limit:
        quote += " " + candidates[i]
        i += 1
    return quote
