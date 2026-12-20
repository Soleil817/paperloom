"""分块器：把语义块聚合为可检索 chunk，并保留 heading 路径与页码/bbox 溯源信息。"""

from __future__ import annotations

from app.utils.text import normalize_text, split_sentences, stable_id, truncate


def _tail_context(text: str, limit: int) -> str:
    """按整句截取尾部上下文，避免下一 chunk 以 “e original ...” 这类断词开头。"""
    tail = ""
    for sentence in reversed(split_sentences(text)):
        if len(tail) + len(sentence) > limit:
            break
        tail = f"{sentence} {tail}".strip()
    return tail if len(tail) >= 40 else ""


def build_chunks(
    blocks: list[dict],
    paper_id: str,
    title: str,
    target_chars: int = 700,
    overlap_chars: int = 120,
) -> list[dict]:
    """按「标题路径 + 目标长度」聚合 chunk。

    设计考量：
    - 不以固定字符窗口切分，避免把公式/表格切断，保留语义完整性；
    - 每个 chunk 记录首块与末块的页码与 bbox，前端可精确定位原文；
    - 携带 heading_path，使回答能说明「结论出自 4.2 节」。
    """
    chunks: list[dict] = []
    heading_stack: list[tuple[int, str]] = []
    buffer: list[dict] = []
    pending_overlap = 0

    def current_path() -> list[str]:
        return [text for _, text in heading_stack]

    def real_boxes() -> list[list[float]]:
        """真实块的 bbox：跳过重叠种子块，避免相邻来源高亮到同一位置。"""
        return [
            b["bbox"]
            for b in buffer
            if b.get("bbox") and not (b.get("meta") or {}).get("overlap")
        ]

    def flush() -> None:
        nonlocal buffer, pending_overlap
        if not buffer:
            return
        # 只有重叠种子、没有真实块（如紧接标题触发二次 flush）时直接丢弃，
        # 否则会产生与上一 chunk 尾部完全重复的「幽灵片」
        if not any(not (b.get("meta") or {}).get("overlap") for b in buffer):
            buffer = []
            pending_overlap = 0
            return
        text_parts = [b["text"] for b in buffer if b.get("text")]
        text = normalize_text("\n".join(text_parts))
        if len(text) < 12:
            buffer = []
            return
        pages = [b["page"] for b in buffer]
        boxes = real_boxes()
        first_box = boxes[0] if boxes else next((b["bbox"] for b in buffer if b.get("bbox")), [0, 0, 0, 0])
        last_box = boxes[-1] if boxes else first_box
        chunks.append(
            {
                "chunk_id": stable_id("chk", paper_id, min(pages), len(chunks), text[:60]),
                "paper_id": paper_id,
                "paper_title": title,
                "page": min(pages),
                "page_end": max(pages),
                # 溯源高亮用首块的精确 bbox，而不是整个 chunk 的并集
                "bbox": [round(v, 2) for v in first_box],
                "bboxes": [[round(v, 2) for v in box] for box in boxes[:12]],
                "text": text,
                # 开头有多少字符是上一 chunk 的尾部上下文（引用摘录需跳过）
                "overlap_chars": pending_overlap,
                "heading_path": current_path(),
                "block_ids": [b["id"] for b in buffer],
                "kind": buffer[0]["type"],
            }
        )
        # 尾部重叠：只保留完整句子，作为下一 chunk 的上下文种子
        tail = _tail_context(text, overlap_chars) if overlap_chars else ""
        buffer = []
        pending_overlap = len(tail)
        if tail:
            buffer.append(
                {
                    "id": stable_id("ovl", paper_id, len(chunks), tail),
                    "type": "paragraph",
                    "page": pages[-1],
                    "bbox": last_box,
                    "text": tail,
                    "meta": {"overlap": True},
                }
            )

    for block in blocks:
        kind = block["type"]
        if kind == "heading":
            flush()
            level = int(block.get("level") or 4)
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, truncate(block["text"], 120)))
            continue
        if kind in ("figure",) and not block.get("text"):
            continue
        if kind in ("page_number", "footer"):
            continue
        block_text = block.get("text") or ""
        if kind == "table":
            block_text = "[表格]\n" + block_text
        elif kind == "formula":
            block_text = "[公式] " + block_text
        elif kind == "caption":
            block_text = "[题注] " + block_text
        buffer.append({**block, "text": block_text})
        buffered = sum(len(b["text"]) for b in buffer)
        if buffered >= target_chars:
            flush()

    flush()
    # 去掉纯重叠块产生的碎片
    return [c for c in chunks if len(c["text"]) >= 20]
