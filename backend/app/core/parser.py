"""多模态 PDF 解析器。

覆盖赛题要求：
- 单/双栏版面识别与阅读顺序还原；
- 标题树（多级 heading）、公式、表格、图片、题注、参考文献抽取；
- 扫描件识别（无文本层时给出显式告警，避免静默给出空答案）；
- 正文引用锚点（页码 + bbox），支撑前端「一键无损跳转」。

所有坐标系均为 PDF 点（pt，原点左上角），与前端叠加高亮层一一对应。
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

try:  # PyMuPDF 1.24+ 推荐使用 pymupdf 命名
    import pymupdf as fitz
except ImportError:  # pragma: no cover
    import fitz  # type: ignore

from app.utils.text import normalize_text, stable_id

logger = logging.getLogger(__name__)

OCR_LANG = "eng+chi_sim"
_TESSERACT_DIRS = (
    Path(r"C:\Program Files\Tesseract-OCR"),
    Path(r"C:\Program Files (x86)\Tesseract-OCR"),
)

NUMBERING_RE = re.compile(r"^\s*(?:\d+(?:\.\d+)*|[IVXLC]+)[\.\)]?\s+\S")
KNOWN_SECTIONS = {
    "abstract",
    "introduction",
    "related work",
    "background",
    "method",
    "methods",
    "methodology",
    "approach",
    "model",
    "experiments",
    "experiment",
    "results",
    "evaluation",
    "discussion",
    "conclusion",
    "conclusions",
    "references",
    "bibliography",
    "appendix",
    "limitations",
    "future work",
    "acknowledgements",
    "摘要",
    "引言",
    "相关工作",
    "方法",
    "实验",
    "结果",
    "讨论",
    "结论",
    "参考文献",
}
MATH_CHARS = set("∈∑∫√≈≤≥±×÷∞∂∇αβγδθλμπσφψωΓΔΘΛΞΠΣΦΨΩ⟨⟩∣·")
MATH_FONT_HINTS = ("CM", "STIX", "Symbol", "Math", "MSAM", "MSBM", "EUCAL", "RSFS")
MONO_FONT_HINTS = ("CMTT", "Courier", "Typewriter", "Mono", "txtt", "Inconsolata")
LEAD_IN_RE = re.compile(
    r"^\s*(?:Definition|Theorem|Lemma|Corollary|Proposition|Property|Example|Remark|Algorithm|Listing|Proof)\s+[IVXLC\d]",
    re.IGNORECASE,
)
REF_START_RE = re.compile(r"^\s*\[\d{1,3}\]\s+\S")
CAPTION_RE = re.compile(r"^\s*(?:Fig(?:ure)?|Table|图|表)\s*\.?\s*([IVXLC]+|\d+)", re.IGNORECASE)
REF_ITEM_RE = re.compile(r"^\s*(?:\[(\d+)\]|(\d+)[\.\)])\s+")
REF_MARKER_RE = re.compile(r"\[([A-Za-z+]{2,6}\d{1,2}|\d{1,3})\]\s*")
CITE_RE = re.compile(r"\[(\d+(?:\s*[,，\-–]\s*\d+)*)\]")
ALNUM_CITE_RE = re.compile(
    r"\[([A-Za-z][A-Za-z+]{1,7}\d{1,2}(?:\s*[,，;；]\s*[A-Za-z][A-Za-z+]{1,7}\d{1,2})*)\]"
)
ARXIV_RE = re.compile(r"arXiv[:\s]*(\d{4}\.\d{4,5})(v\d+)?", re.IGNORECASE)
YEAR_RE = re.compile(r"(19|20)\d{2}")
ABSTRACT_RE = re.compile(r"^\s*(?:abstract|摘\s*要)\s*(?:[—–\-:：.]\s*|$)", re.IGNORECASE)
TERMS_RE = re.compile(r"^\s*(?:index terms|key\s*words?|关键词)\b", re.IGNORECASE)
MARGIN_TEXT_RE = re.compile(
    r"^\s*(?:©|\(c\)\s|copyright\b|personal use of this material|"
    r"reuse of any copyrighted component|authorized licensed use|"
    r"downloaded (?:from|by)\b|this article is protected|all rights reserved|"
    r"arxiv:\S+\s+\[|preprint\b|page \d+ of \d+)",
    re.IGNORECASE,
)


@dataclass
class Line:
    text: str
    bbox: tuple[float, float, float, float]
    size: float
    bold: bool
    font: str
    page: int
    column: int = 0
    full_width: bool = False
    math: bool = False
    mono: bool = False


@dataclass
class ParsedDoc:
    paper_id: str
    title: str
    authors: list[str]
    year: int | None
    arxiv_id: str | None
    abstract: str
    page_count: int
    scanned: bool
    two_column: bool
    outline: list[dict] = field(default_factory=list)
    pages: list[dict] = field(default_factory=list)
    blocks: list[dict] = field(default_factory=list)
    references: list[dict] = field(default_factory=list)
    mentions: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ocr_pages: int = 0


def _spans_to_lines(page: fitz.Page, page_no: int) -> list[Line]:
    """把 PyMuPDF 的 span 结构合并为行，并保留字号/加粗/数学字体特征。"""
    raw = page.get_text("dict")
    lines: list[Line] = []
    for block in raw.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            if not spans:
                continue
            text = "".join(s.get("text", "") for s in spans)
            if not text.strip():
                continue
            sizes = [s.get("size", 0) for s in spans if s.get("text", "").strip()]
            fonts = [s.get("font", "") for s in spans]
            flags = [s.get("flags", 0) for s in spans]
            font = max(fonts, key=len) if fonts else ""
            size = max(sizes) if sizes else 0.0
            bold = any(f & 16 for f in flags) or ("Bold" in font or "bold" in font)
            bbox = line.get("bbox") or (0, 0, 0, 0)
            text = normalize_text(text)
            if not text:
                continue
            math_font = any(h in font for h in MATH_FONT_HINTS)
            mono_font = any(h in font for h in MONO_FONT_HINTS)
            math_ratio = sum(1 for ch in text if ch in MATH_CHARS) / max(1, len(text))
            lines.append(
                Line(
                    text=text,
                    bbox=(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])),
                    size=float(size),
                    bold=bold,
                    font=font,
                    page=page_no,
                    math=math_font or math_ratio > 0.12,
                    mono=mono_font,
                )
            )
    return lines


def _is_vertical_text(line: Line) -> bool:
    """判断旋转 90° 的侧边水印（窄而高）。"""
    width = line.bbox[2] - line.bbox[0]
    height = line.bbox[3] - line.bbox[1]
    return width > 0 and height > width * 4 and width < 60


def _is_margin_line(line: Line, page_height: float, body_size: float) -> bool:
    """判断页边水印/版权行：这类行不能参与正文、摘要与标题识别。

    出版社 PDF 常在页脚铺版权声明、在侧边放旋转的 arXiv 水印；它们文本量大、
    位置固定，极易被误判成摘要或标题，导致浮窗只截到版权声明。
    """
    text = line.text.strip()
    if not text:
        return True
    if MARGIN_TEXT_RE.match(text):
        return True
    if _is_vertical_text(line):
        return True  # 旋转 90° 的侧边水印
    # 页脚小字号版权/脚注行
    return line.bbox[1] >= page_height * 0.94 and line.size <= body_size * 0.95


def _body_font_size(lines: list[Line]) -> float:
    """以字符数为权重估计正文字号（众数思想，用分桶近似）。"""
    if not lines:
        return 10.0
    buckets: dict[int, int] = {}
    for ln in lines:
        key = int(round(ln.size * 2))  # 0.5pt 粒度
        buckets[key] = buckets.get(key, 0) + len(ln.text)
    best = max(buckets.items(), key=lambda kv: kv[1])[0]
    return best / 2


def _is_heading(line: Line, body_size: float) -> bool:
    text = line.text.strip()
    if not text or len(text) > 120:
        return False
    if "=" in text and len(text.split()) >= 3:
        return False  # 公式行（形如 score(t) = ...）不当作标题
    lowered = text.lower().rstrip(":：")
    if lowered in KNOWN_SECTIONS:
        return True
    if line.math:
        return False
    if line.font == "ocr":
        # OCR 没有字号/加粗信息，行高波动大；只认「编号 + 短标题」这类显式章节行
        return bool(NUMBERING_RE.match(text) and len(text.split()) <= 8 and text[:1].isdigit())
    numbered = bool(NUMBERING_RE.match(text))
    roman = re.match(r"^\s*[IVXLC]+[\.\)]\s+", text)
    if roman and (len(text) > 60 or "," in text):
        numbered = False  # 文献作者缩写"I."或正文列举，不是罗马数字章节号
    larger = line.size >= body_size * 1.06
    ends_sentence = text.endswith((".", "。", ";", "；", ",")) and not numbered
    if ends_sentence:
        return False
    if numbered and line.size >= body_size * 0.98:
        return True
    if larger and len(text) <= 90:
        return True
    return bool(line.bold and line.size >= body_size * 1.12 and len(text) <= 80)


def _heading_level(line: Line, body_size: float) -> int:
    """层级规则：编号深度优先（1 → L1，3.1 → L2），无编号时按字号相对正文的比例推断。"""
    numbered = re.match(r"^\s*(\d+(?:\.\d+)*)[\.\)]?\s+\S", line.text)
    if numbered:
        return min(4, numbered.group(1).count(".") + 1)
    roman = re.match(r"^\s*([IVXLC]+)[\.\)]\s+", line.text)
    if roman:
        return 1
    lowered = line.text.strip().lower().rstrip(":：")
    if lowered in KNOWN_SECTIONS:
        return 1
    ratio = line.size / max(body_size, 1e-6)
    if ratio >= 1.35:
        return 1
    if ratio >= 1.18:
        return 2
    if ratio >= 1.06:
        return 3
    return 4


def _split_columns(page: fitz.Page, lines: list[Line]) -> None:
    """判定双栏并给每行打上 column/full_width 标记（原地修改）。

    判据：行宽超过页面 62% 视为通栏（标题/摘要/大表格）；其余按中心点落左/右栏；
    两栏字符量都超过 20% 才认定为双栏版式。
    """
    width = page.rect.width
    mid = width / 2
    full_width_limit = width * 0.62
    left_chars = right_chars = 0
    for ln in lines:
        x0, _, x1, _ = ln.bbox
        if (x1 - x0) >= full_width_limit:
            ln.full_width = True
            ln.column = -1
            continue
        if (x0 + x1) / 2 < mid:
            ln.column = 0
            left_chars += len(ln.text)
        else:
            ln.column = 1
            right_chars += len(ln.text)
    total = left_chars + right_chars
    # 单栏排版里长行会横跨中缝；这种线条占比高时不能判成双栏，否则阅读顺序会被打乱
    crossing = sum(1 for ln in lines if ln.bbox[0] < mid - 8 and ln.bbox[2] > mid + 8)
    crossing_ratio = crossing / max(1, len(lines))
    two_column = (
        total > 200
        and left_chars / total > 0.2
        and right_chars / total > 0.2
        and crossing_ratio <= 0.25
    )
    if not two_column:
        for ln in lines:
            ln.column = 0
            ln.full_width = False


def _reading_order(lines: list[Line]) -> list[Line]:
    """还原阅读顺序：通栏区域（标题/摘要/跨栏大表）作为切带块，带内先左栏后右栏。

    通栏行常整段出现（例如摘要 4-6 行），必须合并成「区域」再切带，
    否则每一行都会成为切带点，导致右栏文字被插进摘要中间。
    """
    if not lines:
        return []
    full = sorted([ln for ln in lines if ln.full_width], key=lambda ln: (ln.bbox[1], ln.bbox[0]))
    columnar = [ln for ln in lines if not ln.full_width]
    ordered: list[Line] = []

    zones: list[list[Line]] = []
    for ln in full:
        height = max(ln.bbox[3] - ln.bbox[1], 6.0)
        if zones and ln.bbox[1] - zones[-1][-1].bbox[3] <= height * 0.8:
            zones[-1].append(ln)
        else:
            zones.append([ln])

    def emit_band(band: list[Line]) -> None:
        ordered.extend(sorted([ln for ln in band if ln.column == 0], key=lambda ln: (ln.bbox[1], ln.bbox[0])))
        ordered.extend(sorted([ln for ln in band if ln.column == 1], key=lambda ln: (ln.bbox[1], ln.bbox[0])))

    cursor = -1.0
    for zone in zones:
        zone_top = zone[0].bbox[1]
        emit_band([ln for ln in columnar if cursor <= ln.bbox[1] < zone_top])
        ordered.extend(sorted(zone, key=lambda ln: (ln.bbox[1], ln.bbox[0])))
        cursor = max(ln.bbox[3] for ln in zone)
    emit_band([ln for ln in columnar if ln.bbox[1] >= cursor])
    return ordered


def _merge_lines_to_blocks(lines: list[Line], body_size: float, page_no: int, paper_id: str) -> list[dict]:
    """按行距/缩进/字号合并为语义块，并给出块类型。"""
    blocks: list[dict] = []
    buffer: list[Line] = []

    def flush(kind: str, level: int | None = None) -> None:
        if not buffer:
            return
        text = normalize_text(" ".join(ln.text for ln in buffer))
        bbox = [
            min(ln.bbox[0] for ln in buffer),
            min(ln.bbox[1] for ln in buffer),
            max(ln.bbox[2] for ln in buffer),
            max(ln.bbox[3] for ln in buffer),
        ]
        if kind == "page_number":
            buffer.clear()
            return
        blocks.append(
            {
                "id": stable_id("blk", paper_id, page_no, len(blocks), text[:40]),
                "type": kind,
                "page": page_no,
                "text": text,
                "bbox": [round(v, 2) for v in bbox],
                "level": level,
                "column": buffer[0].column,
                "font_size": round(buffer[0].size, 2),
                "meta": {"mono": True} if sum(1 for ln in buffer if ln.mono) / len(buffer) > 0.5 else {},
            }
        )
        buffer.clear()

    for ln in lines:
        text = ln.text.strip()
        if re.fullmatch(r"[-–—]?\s*\d{1,4}\s*[-–—]?", text):
            continue  # 页码
        heading = _is_heading(ln, body_size)
        # 文献条目内部一律接着合并：正体/斜体切换、缩进续行都属于同一条文献
        ref_start = bool(REF_START_RE.match(text)) and ln.size < body_size * 0.96
        in_reference = (
            bool(buffer)
            and bool(REF_START_RE.match(buffer[0].text))
            and buffer[0].size < body_size * 0.96
        )
        if in_reference and not ref_start:
            buffer.append(ln)
            continue
        if heading:
            flush("paragraph")
            buffer.append(ln)
            flush("heading", _heading_level(ln, body_size))
            continue
        # Definition/Theorem/Algorithm 等引题换块，避免与上一段粘连成跨段大块；
        # 参考文献条目按「[N]」切块，正文小字号编号不会误伤
        if buffer and (ref_start or (LEAD_IN_RE.match(text) and not buffer[-1].mono)):
            flush("paragraph")
        if buffer:
            prev = buffer[-1]
            gap = ln.bbox[1] - prev.bbox[3]
            line_h = max(prev.bbox[3] - prev.bbox[1], 1.0)
            size_shift = abs(ln.size - prev.size) > max(1.6, body_size * 0.18)
            column_shift = ln.column != prev.column
            big_gap = gap > line_h * 1.35 or gap < -line_h * 2
            indent_shift = abs(ln.bbox[0] - prev.bbox[0]) > body_size * 2.2 and prev.text.endswith(
                (".", "。", ":", "：")
            )
            # 粗体起头的小标题（Definition/Theorem/条目名）单独成块，避免与上段粘一起
            style_lead = (
                ln.bold
                and not prev.bold
                and not ln.mono
                and (len(text) <= 120 or bool(LEAD_IN_RE.match(text)))
            )
            if column_shift or size_shift or big_gap or indent_shift or style_lead:
                flush("formula" if ln.math and prev.math else "paragraph")
        buffer.append(ln)
    flush("paragraph")
    return _complete_sentences(_merge_fragments(_merge_reference_tails(blocks)))


def _merge_reference_tails(blocks: list[dict]) -> list[dict]:
    """双栏排版会把文献的末行排到栏尾，读序上脱离条目；这里并回上一条文献。"""
    merged: list[dict] = []
    for block in blocks:
        prev = merged[-1] if merged else None
        if (
            prev
            and REF_START_RE.match(prev["text"])
            and not REF_START_RE.match(block["text"])
            and prev["column"] == block["column"]
            and block["type"] in ("paragraph", "heading")
            and len(block["text"]) <= 200
            and abs(block["bbox"][1] - prev["bbox"][3]) <= 10
        ):
            prev["text"] = f"{prev['text']} {block['text']}".strip()
            prev["bbox"] = _union_bbox([prev, block])
            continue
        merged.append(block)
    return merged


def _complete_sentences(blocks: list[dict]) -> list[dict]:
    """块末尾停在句中时把紧邻的下一块并进来，避免裁出半句话。

    两种情况：以逗号/连词收尾，或以非终止符收尾而下一块以小写字母/标点接续。
    """
    weak_end = (",", "，", "、", "and", "or", "but", "that", "which", "with", "for", "the", "of", "to")
    terminals = (".", "。", "!", "?", "！", "？", ";", "；", ":", "：")
    merged: list[dict] = []
    for block in blocks:
        prev = merged[-1] if merged else None
        if (
            prev
            and prev["type"] in ("paragraph", "abstract")
            and block["type"] in ("paragraph", "abstract")
            and prev["column"] == block["column"]
            and 0 <= block["bbox"][1] - prev["bbox"][3] <= 8
            and len(block["text"]) <= 1200
        ):
            tail = prev["text"].rstrip()
            head = block["text"].lstrip()
            continues = bool(tail) and not tail.endswith(terminals) and (
                tail.endswith(weak_end) or (bool(head) and (head[0].islower() or head[0] in ",;，；、)"))
            )
            if continues:
                prev["text"] = f"{prev['text']} {block['text']}".strip()
                prev["bbox"] = _union_bbox([prev, block])
                continue
        merged.append(block)
    return merged


def _merge_fragments(blocks: list[dict]) -> list[dict]:
    """把公式边缘逸出的单字符碎片（如 "U"）并回上一块，避免它截走后续正文。"""
    merged: list[dict] = []
    for block in blocks:
        prev = merged[-1] if merged else None
        if (
            prev
            and len(block["text"].strip()) <= 3
            and block["type"] in ("paragraph", "formula")
            and prev["type"] in ("paragraph", "abstract")
            and prev["column"] == block["column"]
            and -6 <= block["bbox"][1] - prev["bbox"][3] <= 4
        ):
            prev["text"] = f"{prev['text']} {block['text']}".strip()
            prev["bbox"] = _union_bbox([prev, block])
            continue
        merged.append(block)
    return merged


def _extract_tables(page: fitz.Page, paper_id: str, page_no: int) -> list[dict]:
    """抽取表格：同时保留 markdown / csv，供后续转 Mermaid / TikZ。"""
    blocks: list[dict] = []
    try:
        finder = page.find_tables()
        tables = list(getattr(finder, "tables", []) or [])
    except Exception:  # noqa: BLE001 - 表格识别失败不能中断整篇解析
        return blocks
    for idx, table in enumerate(tables):
        try:
            rows = table.extract()
        except Exception:  # noqa: BLE001
            continue
        rows = [[(cell or "").strip() for cell in row] for row in rows if row]
        if len(rows) < 2:
            continue
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        header, body = rows[0], rows[1:]
        md = ["| " + " | ".join(header) + " |", "| " + " | ".join(["---"] * width) + " |"]
        md += ["| " + " | ".join(r) + " |" for r in body]
        csv_text = "\n".join(",".join(f'"{c}"' for c in r) for r in rows)
        bbox = [round(float(v), 2) for v in table.bbox]
        blocks.append(
            {
                "id": stable_id("tbl", paper_id, page_no, idx, csv_text[:60]),
                "type": "table",
                "page": page_no,
                "text": "\n".join(md),
                "bbox": bbox,
                "level": None,
                "column": 0,
                "font_size": None,
                "meta": {"markdown": "\n".join(md), "csv": csv_text, "rows": rows, "index": idx},
            }
        )
    return blocks


def _overlap_ratio(box: list[float], other: list[float]) -> float:
    """返回较小矩形被较大矩形覆盖的比例，用于判断「整块落在图表区域内」。"""
    a, b = fitz.Rect(box), fitz.Rect(other)
    inter = a & b
    if inter.is_empty:
        return 0.0
    smaller = min(a.get_area(), b.get_area())
    return inter.get_area() / max(smaller, 1e-6)


def _text_chars_in(page: fitz.Page, box: list[float]) -> int:
    """统计区域内的正文字符数：图表只有少量刻度标签，表格/正文区域会远高于阈值。"""
    total = 0
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            line_rect = fitz.Rect(line.get("bbox") or (0, 0, 0, 0))
            if not line_rect.is_empty and _overlap_ratio(list(line_rect), box) >= 0.8:
                total += sum(len(span.get("text", "")) for span in line.get("spans", []))
    return total


def _vector_figure_boxes(page: fitz.Page) -> list[list[float]]:
    """把矢量绘图（matplotlib 导出的图常为纯路径）聚合成整幅图的 bbox。

    只靠 `page.get_images` 会漏掉这类图，导致点击时只能框到某个刻度文本块、
    裁出来的图被切掉一半，所以这里按邻近关系合并路径并过滤正文区域。
    """
    page_rect = page.rect
    page_area = page_rect.width * page_rect.height
    rects = [fitz.Rect(item["rect"]) for item in page.get_drawings() if item.get("rect")]
    rects = [rect for rect in rects if rect.width > 0 and rect.height > 0]
    if not rects:
        return []

    mid = page_rect.width / 2

    def crosses_gutter(a: fitz.Rect, b: fitz.Rect) -> bool:
        """分处左右两栏的两个矢量块不合并，避免把对侧栏的边框拼成整页宽带。"""
        return (a.x1 <= mid + 8 and b.x0 >= mid - 8) or (b.x1 <= mid + 8 and a.x0 >= mid - 8)

    boxes: list[fitz.Rect] = []
    for rect in sorted(rects, key=lambda r: (r.y0, r.x0)):
        hit = next(
            (
                box
                for box in boxes
                if not crosses_gutter(box, rect) and (box + (-16, -16, 16, 16)).intersects(rect)
            ),
            None,
        )
        if hit is None:
            boxes.append(fitz.Rect(rect))
        else:
            hit |= rect

    # 单轮合并可能留下互相重叠的框，收敛到稳定
    merged = True
    while merged:
        merged = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                if crosses_gutter(boxes[i], boxes[j]):
                    continue
                if (boxes[i] + (-16, -16, 16, 16)).intersects(boxes[j]):
                    boxes[i] |= boxes.pop(j)
                    merged = True
                    break
            if merged:
                break

    kept: list[list[float]] = []
    for box in boxes:
        area = box.get_area()
        if area < page_area * 0.03 or area > page_area * 0.9:
            continue
        if box.width < page_rect.width * 0.2 or box.height < 40:
            continue
        box &= page_rect
        candidate = [round(v, 2) for v in (box.x0, box.y0, box.x1, box.y1)]
        # 表格网格线同样是矢量路径，用区域内文字量把表格排除掉（图表只有刻度/图例文字）
        if _text_chars_in(page, candidate) > 900:
            continue
        kept.append(candidate)
    return kept


def _drop_figure_labels(page_blocks: list[dict], figures: list[dict]) -> list[dict]:
    """图表里的标题与刻度标签会被解析成正文段落，这里合并进图表区域避免碎片化。"""
    if not figures:
        return page_blocks
    kept: list[dict] = []
    for block in page_blocks:
        text = block["text"].strip().lower()
        is_label = (
            block["type"] in ("paragraph", "heading")
            and len(text) <= 120
            and not text.startswith(("fig", "figure", "table", "图", "表"))
        )
        if is_label and any(_overlap_ratio(block["bbox"], figure["bbox"]) >= 0.85 for figure in figures):
            continue
        kept.append(block)
    return kept


def _extract_figures(page: fitz.Page, paper_id: str, page_no: int) -> list[dict]:
    blocks: list[dict] = []
    area = page.rect.width * page.rect.height
    for idx, info in enumerate(page.get_images(full=True)):
        try:
            rects = page.get_image_rects(info[0])
        except Exception:  # noqa: BLE001
            continue
        for rect in rects:
            if rect.width * rect.height < area * 0.02:
                continue
            if rect.width * rect.height > area * 0.9:
                continue  # 整页扫描图是页面本身，不是正文插图
            blocks.append(
                {
                    "id": stable_id("fig", paper_id, page_no, idx, round(rect.y0, 1)),
                    "type": "figure",
                    "page": page_no,
                    "text": "",
                    "bbox": [round(rect.x0, 2), round(rect.y0, 2), round(rect.x1, 2), round(rect.y1, 2)],
                    "level": None,
                    "column": 0,
                    "font_size": None,
                    "meta": {"xref": info[0]},
                }
            )
    for idx, box in enumerate(_vector_figure_boxes(page)):
        if any(_overlap_ratio(box, block["bbox"]) >= 0.8 for block in blocks):
            continue
        blocks.append(
            {
                "id": stable_id("fig", paper_id, page_no, "vec", idx),
                "type": "figure",
                "page": page_no,
                "text": "",
                "bbox": box,
                "level": None,
                "column": 0,
                "font_size": None,
                "meta": {"vector": True},
            }
        )
    return blocks


def _insert_blocks_by_position(
    page_blocks: list[dict], extra_blocks: list[dict], page_width: float, two_column: bool
) -> list[dict]:
    """把表格/图片按纵坐标插回正文顺序，避免统一追加到页尾造成语义错位。

    双栏页面上只在同一栏的区间内查找插入点，防止右栏元素被插进左栏序列。
    """
    ordered = list(page_blocks)
    mid = page_width / 2
    full_width_limit = page_width * 0.62
    right_column_start = next(
        (i for i, block in enumerate(ordered) if block.get("column") == 1), len(ordered)
    )
    for block in extra_blocks:
        x0, y0, x1, y1 = block["bbox"]
        spans_columns = (x1 - x0) >= full_width_limit
        if spans_columns or not two_column:
            start, end = 0, len(ordered)
        elif (x0 + x1) / 2 < mid:
            start, end = 0, min(right_column_start, len(ordered))
        else:
            start, end = min(right_column_start, len(ordered)), len(ordered)
        position = end
        for idx in range(start, end):
            if ordered[idx]["bbox"][1] > y1 - 4:
                position = idx
                break
        ordered.insert(position, block)
    return ordered


def _attach_captions(blocks: list[dict]) -> None:
    """把 Figure/Table 题注挂到最近的图/表上，便于图表理解。"""
    figures = [b for b in blocks if b["type"] in ("figure", "table")]
    for block in blocks:
        match = CAPTION_RE.match(block["text"])
        if not block["text"] or not match or block["type"] != "paragraph":
            continue
        if len(block["text"]) > 240:
            continue
        block["type"] = "caption"
        best, best_gap = None, float("inf")
        for fig in figures:
            gap = min(
                abs(block["bbox"][1] - fig["bbox"][3]),
                abs(fig["bbox"][1] - block["bbox"][3]),
            )
            if gap < best_gap:
                best, best_gap = fig, gap
        if best is not None and best_gap < 80:
            best["meta"]["caption"] = block["text"]
            block["meta"]["attached_to"] = best["id"]
            # 题注常被拆成两行（TABLE VI / SUMMARY OF ...），把紧邻的短行一起挂上
            for other in blocks:
                if other is block or other["type"] != "paragraph" or len(other["text"]) > 240:
                    continue
                if other["bbox"][2] < block["bbox"][0] - 8 or other["bbox"][0] > block["bbox"][2] + 8:
                    continue  # 与题注水平不相交，属于另一栏
                gap = other["bbox"][1] - block["bbox"][3]
                if 0 <= gap <= 12 and other["bbox"][3] <= best["bbox"][1] + 4:
                    other["type"] = "caption"
                    other["meta"]["attached_to"] = best["id"]


def _union_bbox(blocks: list[dict]) -> list[float]:
    return [
        round(min(b["bbox"][0] for b in blocks), 2),
        round(min(b["bbox"][1] for b in blocks), 2),
        round(max(b["bbox"][2] for b in blocks), 2),
        round(max(b["bbox"][3] for b in blocks), 2),
    ]


def _group_blocks(blocks: list[dict]) -> None:
    """把语义上一体的内容合并成同一命中区。

    典型场景：「题目 + 其下正文/公式」、图表与其题注。阅读器与原文浮窗都以
    ``meta.group_bbox`` 作为框选范围，避免点标题只截到半截、点正文漏掉标题。
    """
    by_id = {block["id"]: block for block in blocks}

    # 图表与其题注（题注可能在图上方或下方）
    for block in blocks:
        attached = block.get("meta", {}).get("attached_to")
        target = by_id.get(attached) if isinstance(attached, str) else None
        if target is None:
            continue
        # 同一图表可能挂多条题注（编号行 + 说明行），逐个并集，不能覆盖
        boxes = [block["bbox"], target["bbox"]]
        for item in (block, target):
            existing = item.get("meta", {}).get("group_bbox")
            if isinstance(existing, list):
                boxes.append(existing)
        box = [
            round(min(b[0] for b in boxes), 2),
            round(min(b[1] for b in boxes), 2),
            round(max(b[2] for b in boxes), 2),
            round(max(b[3] for b in boxes), 2),
        ]
        block["meta"]["group_bbox"] = box
        target["meta"]["group_bbox"] = box

    index = 0
    while index < len(blocks):
        first = blocks[index]
        lead_in = (
            first["type"] == "paragraph"
            and len(first["text"]) <= 300
            and bool(LEAD_IN_RE.match(first["text"]))
        )
        if first["type"] not in ("heading", "formula") and not lead_in:
            index += 1
            continue
        members = [first]
        cursor = index + 1
        # 标题/引题可以带一整段正文；公式只吸收公式行/编号等短碎片，避免把下文整段圈进来
        lead_in = lead_in or bool(LEAD_IN_RE.search(first["text"]))
        max_chars = 80 if first["type"] == "formula" and not lead_in else 1200
        while cursor < len(blocks) and len(members) < 5:
            nxt = blocks[cursor]
            prev = members[-1]
            if nxt["type"] not in ("paragraph", "abstract", "caption", "formula"):
                break
            if first["column"] != -1 and nxt["column"] != first["column"]:
                break
            gap = nxt["bbox"][1] - prev["bbox"][3]
            if gap > 14 or gap < -8 or len(nxt["text"]) > max_chars:
                break
            members.append(nxt)
            cursor += 1
        if len(members) > 1:
            box = _union_bbox(members)
            for member in members:
                member["meta"]["group_bbox"] = box
        index = cursor if len(members) > 1 else index + 1


def _group_code_units(blocks: list[dict]) -> None:
    """连续的等宽字体行（伪代码/算法）合并为同一命中区。

    伪代码逐行缩进，普通合并会拆成十几块，点哪行都只截到几行；这里整体成框。
    """
    run: list[dict] = []

    def flush_run() -> None:
        if len(run) > 1:
            box = _union_bbox(run)
            for item in run:
                item["meta"]["group_bbox"] = box
        run.clear()

    for block in blocks:
        if block["type"] in ("paragraph", "heading") and block["meta"].get("mono"):
            if run:
                prev = run[-1]
                gap = block["bbox"][1] - prev["bbox"][3]
                if block["column"] != prev["column"] or gap > 10 or gap < -6:
                    flush_run()
            run.append(block)
        else:
            flush_run()
    flush_run()


ALGO_START_RE = re.compile(r"^\s*Algorithm\s+\d+", re.IGNORECASE)


def _group_algorithm_units(blocks: list[dict], page_width: float) -> None:
    """以「Algorithm N」为起点把整段伪代码合成一个命中区，避免只框到中间几行。"""
    index = 0
    while index < len(blocks):
        first = blocks[index]
        if not ALGO_START_RE.match(first["text"]):
            index += 1
            continue
        if first["column"] == 0:
            left, right = 0.0, page_width / 2
        elif first["column"] == 1:
            left, right = page_width / 2, page_width
        else:
            left, right = 0.0, page_width
        members = [first]
        cursor = index + 1
        while cursor < len(blocks) and len(members) < 40:
            nxt = blocks[cursor]
            prev = members[-1]
            if nxt["column"] != first["column"]:
                break
            gap = nxt["bbox"][1] - prev["bbox"][3]
            if gap > 12 or gap < -8 or len(nxt["text"]) > 1500:
                break
            if nxt["bbox"][0] < left - 8 or nxt["bbox"][2] > right + 8:
                break
            if len(nxt["text"]) > 200 and nxt["text"].count(". ") >= 2:
                break  # 明显是正文段落，止步
            members.append(nxt)
            cursor += 1
        if len(members) > 1:
            box = _union_bbox(members)
            for member in members:
                member["meta"]["group_bbox"] = box
        index = cursor if len(members) > 1 else index + 1


def _mark_abstract(blocks: list[dict], body_size: float) -> None:
    """把「Abstract/摘要」及其续段标成 abstract，并合并成同一命中区。

    摘要常被排版拆成多块（「Abstract」小标题、跨栏正文、栏尾续句），只标首块会
    让浮窗只截到一行；这里按几何位置向下吸收同栏/同左边界的续段，直到章节标题、
    关键词或大间距为止。部分模板的摘要正文排在小标题之上（通栏块被排在前面），
    因此不能按列表相邻关系合并，必须按 y 坐标找最近的下一块。
    """
    head_index = None
    for index, block in enumerate(blocks):
        if block["type"] in ("paragraph", "heading", "abstract") and ABSTRACT_RE.match(block["text"]):
            head_index = index
            break
    if head_index is None:
        return
    head = blocks[head_index]
    head["type"] = "abstract"
    members = [head]
    consumed = {head_index}
    bottom = head["bbox"][3]
    while len(members) < 8:
        candidate: tuple[int, dict] | None = None
        for index, block in enumerate(blocks):
            if index in consumed or block["type"] not in ("paragraph", "heading", "abstract"):
                continue
            top = block["bbox"][1]
            if top < bottom - 4 or top - bottom > 24:
                continue
            # 只看水平方向与摘要标题有重叠的块，另一栏的正文不会被吸进来
            if block["bbox"][2] < head["bbox"][0] - 8 or block["bbox"][0] > head["bbox"][2] + 8:
                continue
            if candidate is None or top < candidate[1]["bbox"][1]:
                candidate = (index, block)
        if candidate is None:
            break
        index, block = candidate
        text = block["text"]
        if TERMS_RE.match(text):
            break  # Index Terms / Keywords 不属于摘要
        if re.match(r"^\s*[∗*†‡§¶]", text):
            break  # 脚注（∗Equal contribution / †Work performed）
        if block["font_size"] and block["font_size"] < body_size * 0.9:
            break  # 小字号脚注/版权行
        if block["type"] == "heading":
            break  # 章节标题（1 Introduction / Related Work）标志摘要结束
        block["type"] = "abstract"
        members.append(block)
        consumed.add(index)
        bottom = max(bottom, block["bbox"][3])
    if len(members) > 1:
        box = _union_bbox(members)
        for member in members:
            member["meta"]["group_bbox"] = box
        # 版面重排可能把摘要正文排在小标题前，按 y 还原阅读顺序
        slots = sorted(consumed)
        for slot, member in zip(slots, sorted(members, key=lambda b: (b["bbox"][1], b["bbox"][0])), strict=False):
            blocks[slot] = member


def _parse_references(blocks: list[dict]) -> list[dict]:
    """解析参考文献列表（支持 [n] / n. / 作者年份 混排）。

    参考文献在块合并后可能粘成一整段，因此按 ``[n]`` 标记重新切分。
    """
    collected: list[str] = []
    in_refs = False
    body_sizes = sorted(
        block["font_size"]
        for block in blocks
        if block["type"] in ("paragraph", "abstract") and block.get("font_size")
    )
    body_size = body_sizes[len(body_sizes) // 2] if body_sizes else 10.0
    for block in blocks:
        if block["type"] == "heading":
            title = block["text"].lower().strip(":： ")
            if title in ("references", "bibliography", "参考文献"):
                in_refs = True
                continue
            # 参考文献之后的字号更大的标题是附录/补充材料（如「A」「Attention Visualizations」），应停止收集
            bigger = (block.get("font_size") or 0) >= body_size * 1.08
            if in_refs and block["level"] <= 2 and bigger:
                break
        if in_refs and block.get("text") and block["type"] != "footer":
            collected.append(block["text"])

    refs: list[dict] = []
    # 用换行拼接，保留每个文本块的起点，供字母编号（如 [VSP+17]）判断是否为新条目
    for index, (marker, raw) in enumerate(_segment_references("\n".join(collected)), start=1):
        if len(raw) < 6:
            continue
        year_match = YEAR_RE.search(raw[-40:]) or YEAR_RE.search(raw)
        arxiv_match = ARXIV_RE.search(raw)
        refs.append(
            {
                "key": marker or str(index),
                "index": index,
                "raw": raw,
                "title": _guess_reference_title(raw),
                "authors": _guess_reference_authors(raw),
                "year": int(year_match.group(0)) if year_match else None,
                "arxiv_id": arxiv_match.group(1) if arxiv_match else None,
            }
        )
    return refs


def _segment_references(text: str) -> list[tuple[str | None, str]]:
    """把参考文献长文切成单条记录，返回 ``(编号标记, 正文)``。

    支持三种编号风格：``[12]``、``[VSP+17]`` 这类字母+年份、以及 ``12.`` 数字编号。
    数字编号要求递增（防止正文里的 [12] 被误判成新条目），字母编号只认行首。
    """
    text = normalize_text(text)
    if not text:
        return []
    starts: list[re.Match[str]] = []
    last_number = 0
    for match in REF_MARKER_RE.finditer(text):
        token = match.group(1)
        if token.isdigit():
            number = int(token)
            # 首个数字编号作为锚点（参考文献可能从 [5] 开始），其余必须递增
            if not starts or number == last_number + 1:
                starts.append(match)
                last_number = number
        elif match.start() == 0 or text[match.start() - 1] == "\n":
            starts.append(match)
    if len(starts) >= 2:
        segments: list[tuple[str | None, str]] = []
        for i, match in enumerate(starts):
            end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
            segment = text[match.end() : end].strip(" .;；\n")
            if segment:
                segments.append((match.group(1), segment))
        return segments
    parts = re.split(r"(?<=\s)(?=\d{1,3}[\.\)]\s)", text)
    return [(None, part.strip(" .;；")) for part in parts if part.strip()]


_AUTHOR_AND_RE = re.compile(r",\s*and\s+[A-Z]\.?")
_NAME_CHUNK_RE = re.compile(r"[A-Z][\w'’.-]*(?:\s+[A-Z]\.?)?(?:\s+[A-Z][\w'’.-]*)?")
_TWO_WORD_NAME_RE = re.compile(r"[A-Z][a-z'’.-]+ [A-Z][a-z'’.-]+")
_HYPHEN_BREAK_RE = re.compile(r"\b([A-Za-z]{3,})-\s+([a-z]{3,})")
_VENUE_PREFIX_RE = re.compile(
    r"^(?:in\s+)?(?:proceedings|proc\.|ieee|acm|curran|advances|journal|transactions|"
    r"conference|arxiv|corr|springer|elsevier|mit\s+press|pp\.|vol\.)",
    re.IGNORECASE,
)


def _looks_like_author_list(part: str) -> bool:
    """判断片段是否更像作者列表而非标题。"""
    if part.count(",") >= 3:
        return True
    words = part.split()
    initials = sum(1 for word in words if re.fullmatch(r"[A-Z]\.?", word))
    if initials >= 2 or _AUTHOR_AND_RE.search(part):
        return True
    # 以单个大写字母/缩写结尾的片段通常是「名 + 姓首字母」被句点切开的残留
    if re.fullmatch(r"[A-Z]\.?", words[-1]):
        return True
    # "Jimmy Lei Ba, Jamie Ryan Kiros, and Geoffrey E Hinton"：逗号分隔的纯姓名串
    if part.count(",") >= 2 and " and " in part:
        chunks = [c.strip() for c in re.split(r",\s*|\s+and\s+", part) if c.strip()]
        name_chunks = [c for c in chunks if _NAME_CHUNK_RE.fullmatch(c)]
        if len(name_chunks) == len(chunks) and sum(1 for c in chunks if len(c.split()) >= 2) >= 2:
            return True
    # "Xinlei Chen and Kaiming He" 这类无逗号双人作者：两侧都是姓名、且没有小写虚词
    if " and " in part:
        left, right = part.split(" and ", 1)
        name = re.compile(r"[A-Z][\w'’.-]*")
        left_words, right_words = left.split(), right.split()
        names = left_words + right_words
        if left_words and right_words and all(name.fullmatch(word) for word in names):
            if len(left_words) >= 2 and len(right_words) >= 2:
                return True
            # "Kingma and Max Welling"：一侧是姓、一侧是「名 姓」，且整段没有小写虚词
            if max(len(left_words), len(right_words)) >= 2 and not re.search(r"[a-z]{3,}", part):
                return True
    return False


def _fix_hyphenation(text: str) -> str:
    """合并 PDF 断行留下的连字符拆分：``simulta- neous`` → ``simultaneous``。"""
    return _HYPHEN_BREAK_RE.sub(r"\1\2", text)


def _guess_reference_title(raw: str) -> str:
    """从单条参考文献里猜标题：优先取引号内容，其次跳过作者段/出版项。"""
    body = REF_ITEM_RE.sub("", raw).strip()
    quoted = re.search(r"[“\"]([^”\"]{8,220})[”\"]", body)
    if quoted:
        return _fix_hyphenation(quoted.group(1).strip(" ,.;"))
    body = re.split(r"arXiv", body, flags=re.IGNORECASE)[0]
    parts = [p.strip(" ,;") for p in re.split(r"\.\s+", body) if p.strip()]
    for index, part in enumerate(parts):
        words = part.split()
        if not 2 <= len(words) <= 30:
            continue
        if _looks_like_author_list(part) or _VENUE_PREFIX_RE.match(part):
            continue
        if not re.search(r"[a-z]{3,}", part):
            continue
        # 「Francois Chollet」这类首段「名 姓」：真实标题在下一段
        if index == 0 and _TWO_WORD_NAME_RE.fullmatch(part):
            continue
        return _fix_hyphenation(part)[:200]
    return _fix_hyphenation(parts[0] if parts else body)[:200]


def _guess_reference_authors(raw: str) -> list[str]:
    body = REF_ITEM_RE.sub("", raw).strip()
    head = re.split(r"\.\s+|\(\d{4}\)", body)[0]
    names = [n.strip() for n in re.split(r",| and ", head) if n.strip() and len(n.strip()) < 60]
    return names[:6]


def _is_page_artifact(block: dict, width: float, height: float) -> bool:
    """覆盖整页且没有文本的图/表块多半是版式底图，留着会画出整页虚线框、干扰阅读。"""
    if block.get("type") not in ("figure", "table"):
        return False
    if str(block.get("text") or "").strip():
        return False
    bbox = block.get("bbox") or [0, 0, 0, 0]
    area = max(0.0, float(bbox[2]) - float(bbox[0])) * max(0.0, float(bbox[3]) - float(bbox[1]))
    return area >= 0.85 * width * height


def _bump_occurrence(occurrences: dict[str, int], text: str) -> int:
    """累计同一段内同名标记的出现次数，返回本次是第几次。"""
    current = occurrences.get(text, 0)
    occurrences[text] = current + 1
    return current


def _extract_mentions(blocks: list[dict]) -> list[dict]:
    """抽取正文引用锚点：为「引用一键跳转」提供页码与 bbox。

    ``occ`` 记录同一段内相同标记是第几次出现，供后续按顺序取对应矩形，
    避免一段里出现两次 ``[VSP+17]`` 时两处都锚到第一处。
    """
    mentions: list[dict] = []
    for block in blocks:
        if block["type"] not in ("paragraph", "abstract", "caption"):
            continue
        occurrences: dict[str, int] = {}

        for match in CITE_RE.finditer(block["text"]):
            inner = match.group(1)
            occ = _bump_occurrence(occurrences, match.group(0))
            for part in re.split(r"[,，]", inner):
                part = part.strip()
                if not part:
                    continue
                if re.match(r"^\d+\s*[-–]\s*\d+$", part):
                    start, end = [int(x) for x in re.split(r"\s*[-–]\s*", part)]
                    keys = [str(i) for i in range(start, min(end, start + 20) + 1)]
                else:
                    keys = [part]
                for key in keys:
                    mentions.append(
                        {
                            "key": key,
                            "page": block["page"],
                            "bbox": block["bbox"],
                            "text": match.group(0),
                            "occ": occ,
                        }
                    )
        # 字母+年份编号风格（如 [VSP+17]），支持 [DBK+20, TCD+20] 这类合并写法
        for match in ALNUM_CITE_RE.finditer(block["text"]):
            occ = _bump_occurrence(occurrences, match.group(0))
            for key in (part.strip() for part in re.split(r"[,，;；]", match.group(1))):
                if not key:
                    continue
                mentions.append(
                    {
                        "key": key,
                        "page": block["page"],
                        "bbox": block["bbox"],
                        "text": match.group(0),
                        "occ": occ,
                    }
                )
    return mentions


def _mention_token_rects(
    doc: fitz.Document, page_no: int, token: str, block_bbox: list[float]
) -> list[list[float]]:
    """把引用锚点从整段 bbox 收窄到 `[12]` 标记本身，返回该段内全部出现位置。"""
    if page_no < 1 or page_no > doc.page_count:
        return []
    try:
        rects = doc[page_no - 1].search_for(token, clip=fitz.Rect(*block_bbox))
    except Exception:  # 坐标异常时退回整段锚点，不影响解析结果
        return []
    return [
        [round(rect.x0, 2), round(rect.y0, 2), round(rect.x1, 2), round(rect.y1, 2)]
        for rect in rects
    ]


def _split_group_bbox(bbox: list[float], text: str, key: str) -> list[float]:
    """合并引用定位失败时，按字符占比在括号区域内估算单个条目位置。"""
    inner = text.strip("[]")
    pos = inner.find(key)
    if pos < 0 or not inner:
        return bbox
    x0, y0, x1, y1 = bbox
    width = x1 - x0
    return [
        round(x0 + width * pos / len(inner), 2),
        y0,
        round(x0 + width * (pos + len(key)) / len(inner), 2),
        y1,
    ]


def _refine_mentions(doc: fitz.Document, mentions: list[dict]) -> list[dict]:
    """用页面真实文本定位替换段落级 bbox；定位失败则保留原锚点。"""
    cache: dict[tuple[int, str, tuple], list[list[float]]] = {}
    for mention in mentions:
        cache_key = (int(mention["page"]), mention["text"], tuple(mention["bbox"]))
        if cache_key not in cache:
            cache[cache_key] = _mention_token_rects(doc, cache_key[0], cache_key[1], cache_key[2])
        rects = cache[cache_key]
        if rects:
            mention["bbox"] = rects[min(int(mention.get("occ", 0)), len(rects) - 1)]
        # 合并写法（如 [DBK+20, TCD+20]）再按 key 收窄，避免多个条目共用一个命中区
        if rects and re.search(r"[,，;；]", str(mention["text"])):
            sub = _mention_token_rects(doc, int(mention["page"]), str(mention["key"]), mention["bbox"])
            mention["bbox"] = sub[0] if sub else _split_group_bbox(mention["bbox"], str(mention["text"]), str(mention["key"]))
    return mentions


def rebuild_mention_anchors(pdf_path: Path, blocks: list[dict], mentions: list[dict]) -> list[dict]:
    """旧缓存兼容：按当前规则重新抽取并定位引用锚点，失败时退回已有锚点。"""
    if not blocks:
        return refine_mention_anchors(pdf_path, mentions)
    if not pdf_path.exists():
        return _extract_mentions(blocks)
    try:
        with fitz.open(pdf_path) as doc:
            return _refine_mentions(doc, _extract_mentions(blocks))
    except Exception:  # noqa: BLE001 - 打不开 PDF 时保留旧锚点，不影响阅读
        return refine_mention_anchors(pdf_path, mentions)


def refine_mention_anchors(pdf_path: Path, mentions: list[dict]) -> list[dict]:
    """给旧缓存补做引用锚点收窄：解析时已收窄过的会原样返回。"""
    if not mentions or not pdf_path.exists():
        return mentions
    try:
        with fitz.open(pdf_path) as doc:
            return _refine_mentions(doc, mentions)
    except Exception:  # noqa: BLE001 - 收窄失败不应影响阅读
        return mentions


ARXIV_STAMP_RE = re.compile(r"^arxiv:\s*\d{4}\.\d{4,5}v\d+\s*\[[^\]]+\]\s*\d+\s+\w+\s+\d{4}$", re.IGNORECASE)


def _guess_title(first_page_lines: list[Line], body_size: float, metadata_title: str) -> str:
    if metadata_title and len(metadata_title.strip()) > 8 and not metadata_title.lower().endswith(".pdf"):
        return metadata_title.strip()
    clean_lines = [
        ln
        for ln in first_page_lines
        if not ARXIV_STAMP_RE.match(ln.text.strip()) and "@" not in ln.text and ln.text.strip()
    ]
    candidates = [ln for ln in clean_lines if ln.size >= body_size * 1.25 and 10 <= len(ln.text) <= 220]
    if candidates:
        text = max(candidates, key=lambda ln: ln.size * len(ln.text))
        return text.text.strip()
    # 兜底：取首页字号最大的非标注行，避免误把 arXiv 侧边水印当标题
    if clean_lines:
        best = max(clean_lines[:20], key=lambda ln: ln.size * min(len(ln.text), 80))
        if len(best.text.strip()) >= 8:
            return best.text.strip()
    for ln in first_page_lines[:12]:
        if len(ln.text) > 15:
            return ln.text.strip()
    return "Untitled"


AFFILIATION_RE = re.compile(
    r"\s*(?:[·•|]|\s-\s|—)\s*.*$"
    r"|,?\s*(?:School|Department|Dept\.?|Institute|University|College|Laboratory|Lab|Academy|Faculty|Center|Centre)\b.*$",
    re.IGNORECASE,
)

AFFILIATION_HINTS = (
    "university",
    "institute",
    "department",
    "school",
    "college",
    "laboratory",
    "research",
    "google",
    "brain",
    "academy",
    "faculty",
    "center",
    "centre",
    "大学",
    "学院",
    "研究所",
    "实验室",
)


def _guess_authors(first_page_lines: list[Line], body_size: float) -> tuple[list[str], int | None]:
    """从首页作者行提取姓名，先剥离机构/邮箱等附属信息。"""
    for ln in first_page_lines[:40]:
        text = ln.text.strip()
        if "@" in text:
            continue
        segment = AFFILIATION_RE.sub("", text).strip(" ,;·-")
        if not (2 <= len(segment) <= 200):
            continue
        if not (body_size * 0.85 <= ln.size <= body_size * 1.25):
            continue
        if not re.search(r"[A-Z][a-z]+ [A-Z][a-z]+", segment):
            continue
        names = [n.strip(" .,;") for n in re.split(r",|\band\b|、|;", segment) if n.strip(" .,;")]
        names = [n for n in names if 2 <= len(n) <= 60 and not re.search(r"\d|@", n)]
        if 1 <= len(names) <= 12:
            year_match = YEAR_RE.search(text)
            return names[:12], int(year_match.group(0)) if year_match else None

    # 回退：不少双栏模板把每位作者单独排成一行，按连续姓名行收集
    line_names: list[str] = []
    for ln in first_page_lines[:36]:
        text = ln.text.strip()
        lower = text.lower()
        if "@" in text or any(hint in lower for hint in AFFILIATION_HINTS):
            if line_names:
                break
            continue
        if body_size > 0 and not (body_size * 0.68 <= ln.size <= body_size * 1.2):
            continue
        if re.fullmatch(r"[A-Z][A-Za-z.'\-]+(?: [A-Z][A-Za-z.'\-]+){1,3}[∗*†‡]?", text):
            line_names.append(text.rstrip("∗*†‡").strip())
            if len(line_names) >= 12:
                break
    if 1 <= len(line_names) <= 12:
        return line_names, None
    return [], None


def parse_pdf(path: str | Path, paper_id: str) -> ParsedDoc:
    """解析 PDF，返回结构化结果（页面块 + 标题树 + 参考文献 + 引用锚点）。"""
    path = Path(path)
    doc = fitz.open(path)
    warnings: list[str] = []
    all_blocks: list[dict] = []
    pages: list[dict] = []
    scanned_pages = 0
    ocr_pages = 0
    ocr_title = ""
    ocr_authors: list[str] = []
    two_col_pages = 0
    first_page_lines: list[Line] = []
    front_probe = ""
    body_size_global = 10.0

    # 先估计全文正文字号，避免逐页漂移
    sample: list[Line] = []
    for page_no in range(min(doc.page_count, 8)):
        sample.extend(_spans_to_lines(doc[page_no], page_no + 1))
    body_size_global = _body_font_size(sample)

    for page_index in range(doc.page_count):
        page = doc[page_index]
        page_no = page_index + 1
        raw_lines = _spans_to_lines(page, page_no)
        if page_no == 1:
            # 未过滤文本用于识别 arXiv 编号，页边水印不进入版面结构
            front_probe = " ".join(ln.text for ln in raw_lines)
        page_body = _body_font_size(raw_lines) or body_size_global
        lines: list[Line] = []
        margin_lines: list[Line] = []
        for ln in raw_lines:
            if _is_margin_line(ln, page.rect.height, page_body):
                margin_lines.append(ln)
            else:
                lines.append(ln)
        if page_no == 1:
            first_page_lines = lines
        text_chars = sum(len(ln.text) for ln in lines)
        image_area = 0.0
        for info in page.get_images(full=True):
            try:
                for rect in page.get_image_rects(info[0]):
                    image_area += rect.width * rect.height
            except Exception:  # noqa: BLE001
                continue
        page_area = max(page.rect.width * page.rect.height, 1.0)
        page_scanned = text_chars < 120 and image_area / page_area > 0.3
        if page_scanned:
            scanned_pages += 1
            ocr_text = _try_ocr(page)
            if ocr_text:
                raw_lines = [ln.strip() for ln in ocr_text.splitlines() if ln.strip()]
                if page_no == 1:
                    ocr_title, ocr_authors = _ocr_title_and_authors(raw_lines)
                # 优先用 OCR 的真实行坐标：还原分栏与行距，标题树才能建起来
                lines = _ocr_dict_lines(page, page_no)
                if not lines:
                    step = page.rect.height / max(len(raw_lines), 1)
                    lines = [
                        Line(
                            text=normalize_text(ln),
                            bbox=(0, i * step, page.rect.width, (i + 1) * step),
                            size=body_size_global,
                            bold=False,
                            font="ocr",
                            page=page_no,
                        )
                        for i, ln in enumerate(raw_lines)
                    ]
                ocr_pages += 1
                page_scanned = False
            else:
                all_blocks.append(
                    {
                        "id": stable_id("blk", paper_id, page_no, "scanned"),
                        "type": "figure",
                        "page": page_no,
                        "text": "",
                        "bbox": [0, 0, round(page.rect.width, 2), round(page.rect.height, 2)],
                        "level": None,
                        "column": 0,
                        "font_size": None,
                        "meta": {"scanned": True},
                    }
                )
                pages.append(
                    {
                        "page": page_no,
                        "width": round(page.rect.width, 2),
                        "height": round(page.rect.height, 2),
                        "two_column": False,
                        "scanned": True,
                        "blocks": all_blocks[-1:],
                    }
                )
                continue

        body_size = _body_font_size(lines) or body_size_global
        _split_columns(page, lines)
        if any(ln.column == 1 for ln in lines):
            two_col_pages += 1
        ordered = _reading_order(lines)
        page_blocks = _merge_lines_to_blocks(ordered, body_size, page_no, paper_id)

        table_blocks = _extract_tables(page, paper_id, page_no)
        figure_blocks = [
            block
            for block in _extract_figures(page, paper_id, page_no)
            if not any(_overlap_ratio(block["bbox"], table["bbox"]) >= 0.6 for table in table_blocks)
        ]
        page_blocks = _drop_figure_labels(page_blocks, table_blocks + figure_blocks)
        page_blocks = _insert_blocks_by_position(
            page_blocks, table_blocks + figure_blocks, page.rect.width, any(ln.column == 1 for ln in lines)
        )
        _attach_captions(page_blocks)
        _group_blocks(page_blocks)
        _group_code_units(page_blocks)
        _group_algorithm_units(page_blocks, page.rect.width)
        # 排版插入图表/表格后顺序会变，按阅读顺序重排后再补一次「半句话」合并
        page_blocks = _complete_sentences(
            sorted(page_blocks, key=lambda b: (b["column"], b["bbox"][1], b["bbox"][0]))
        )
        if page_no == 1:
            _mark_abstract(page_blocks, body_size)
        # 页脚版权/脚注行不当语义单元，但保留成独立「页脚」块，仍可点开查看
        footer_lines = [ln for ln in margin_lines if ln.text.strip() and not _is_vertical_text(ln)]
        if footer_lines:
            page_blocks.append(
                {
                    "id": stable_id("blk", paper_id, page_no, "footer"),
                    "type": "footer",
                    "page": page_no,
                    "text": normalize_text(" ".join(ln.text.strip() for ln in footer_lines)),
                    "bbox": [
                        round(min(ln.bbox[0] for ln in footer_lines), 2),
                        round(min(ln.bbox[1] for ln in footer_lines), 2),
                        round(max(ln.bbox[2] for ln in footer_lines), 2),
                        round(max(ln.bbox[3] for ln in footer_lines), 2),
                    ],
                    "level": None,
                    "column": -1,
                    "font_size": round(max(ln.size for ln in footer_lines), 2),
                    "meta": {"footer": True},
                }
            )

        # 丢整页底图块；正文块若都横向铺满整页，则判为单栏，避免版式误判
        page_w = float(page.rect.width) or 1.0
        page_h = float(page.rect.height) or 1.0
        page_blocks = [block for block in page_blocks if not _is_page_artifact(block, page_w, page_h)]
        body_blocks = [block for block in page_blocks if block["type"] in ("paragraph", "abstract", "caption")]
        two_column = any(ln.column == 1 for ln in lines)
        if body_blocks and all(
            float(block["bbox"][2]) - float(block["bbox"][0]) >= 0.8 * page_w for block in body_blocks
        ):
            two_column = False
        pages.append(
            {
                "page": page_no,
                "width": round(page.rect.width, 2),
                "height": round(page.rect.height, 2),
                "two_column": two_column,
                "scanned": page_scanned,
                "blocks": page_blocks,
            }
        )
        all_blocks.extend(page_blocks)

    metadata = doc.metadata or {}
    title = _guess_title(first_page_lines, body_size_global, metadata.get("title", ""))
    authors, year = _guess_authors(first_page_lines, body_size_global)
    # OCR 页所有行字号相同，标题启发式会失效；用首屏行序兜底
    if ocr_title and (not title or title.strip().lower() in {"untitled", ""}):
        title = ocr_title
    if not authors and ocr_authors:
        authors = ocr_authors

    # 标题树（排除论文标题本身，避免抢占一级节点）
    outline: list[dict] = []
    stack: list[int] = []
    normalized_title = normalize_text(title)
    for block in all_blocks:
        if block["type"] != "heading":
            continue
        if normalize_text(block["text"]) == normalized_title:
            continue
        level = int(block["level"] or 4)
        while stack and stack[-1] >= level:
            stack.pop()
        stack.append(level)
        outline.append(
            {
                "id": stable_id("out", block["id"]),
                "title": block["text"][:160],
                "level": level,
                "page": block["page"],
                "block_id": block["id"],
                "y": block["bbox"][1],
            }
        )

    full_text_probe = "\n".join(b["text"] for b in all_blocks[:60])
    arxiv_match = (
        ARXIV_RE.search(metadata.get("subject", "") or "")
        or ARXIV_RE.search(front_probe)
        or ARXIV_RE.search(full_text_probe)
    )
    abstract_blocks = [b for b in all_blocks if b["type"] == "abstract"]
    abstract = ""
    if not abstract_blocks:
        for block in all_blocks[:12]:
            if block["type"] == "paragraph" and len(block["text"]) > 200:
                block["type"] = "abstract"
                abstract = block["text"]
                break
    else:
        abstract = " ".join(b["text"] for b in abstract_blocks)
    if not abstract:
        for block in all_blocks[:12]:
            if block["type"] == "paragraph":
                abstract = block["text"]
                break
    if year is None and YEAR_RE.search(full_text_probe):
        year = int(YEAR_RE.search(full_text_probe).group(0))

    references = _parse_references(all_blocks)
    mentions = _refine_mentions(doc, _extract_mentions(all_blocks))
    if scanned_pages:
        if ocr_pages:
            warnings.append(
                f"{scanned_pages}/{doc.page_count} 页为扫描件，已通过 OCR 补齐文本层（{ocr_pages} 页）；"
                "OCR 可能存在字符误差，引用时请以原图为准。"
            )
        else:
            warnings.append(
                f"{scanned_pages}/{doc.page_count} 页为扫描件，未配置 OCR 引擎时仅提供图像与原图对照。"
            )
    doc.close()

    return ParsedDoc(
        paper_id=paper_id,
        title=title,
        authors=authors,
        year=year,
        arxiv_id=arxiv_match.group(1) if arxiv_match else None,
        abstract=abstract[:4000],
        page_count=len(pages),
        # 「扫描件」指原始 PDF 无文本层，即使 OCR 补齐也保留该标记，便于前端提示来源
        scanned=scanned_pages >= max(1, len(pages) // 2),
        two_column=two_col_pages >= max(1, len(pages) // 2),
        outline=outline,
        pages=pages,
        blocks=all_blocks,
        references=references,
        mentions=mentions,
        warnings=warnings,
        ocr_pages=ocr_pages,
    )


_OCR_HEADING_STOP = {"abstract", "introduction", "keywords", "1 introduction"}


def _ocr_title_and_authors(lines: list[str]) -> tuple[str, list[str]]:
    """从 OCR 首屏行序提取标题与作者。

    OCR 行的字号信息全部丢失，正常的字号启发式失效；这里依据阅读顺序：
    标题是摘要/机构行之前的连续行，作者行通常含两个以上逗号。
    """
    title_parts: list[str] = []
    for line in lines[:8]:
        low = line.lower().strip(" .-")
        if not low:
            continue
        if low in _OCR_HEADING_STOP or low.startswith("abstract"):
            break
        if "university" in low or "school of" in low or "institute" in low:
            break
        if line.count(",") >= 2:
            authors = [p.strip(" .;") for p in re.split(r",|\band\b", line) if p.strip(" .;")]
            return normalize_text(" ".join(title_parts)), authors
        title_parts.append(line)
        if len(" ".join(title_parts)) >= 160:
            break
    return normalize_text(" ".join(title_parts)), []


def _ensure_tesseract_on_path() -> None:
    """把常见安装目录加入 PATH；MuPDF 通过 PATH 加载 tesseract 动态库。"""
    for base in _TESSERACT_DIRS:
        if not (base / "tesseract.exe").exists():
            continue
        current = os.environ.get("PATH", "")
        if str(base) not in current:
            os.environ["PATH"] = f"{base};{current}"
        return


def _ocr_tessdata() -> str | None:
    """按优先级选择语言包目录：环境变量 → 项目内置 → 安装目录。"""
    candidates: list[Path] = []
    env_path = os.environ.get("TESSDATA_PREFIX")
    if env_path:
        candidates.append(Path(env_path))
    candidates.append(Path(__file__).resolve().parents[2] / ".tessdata")
    candidates.extend(base / "tessdata" for base in _TESSERACT_DIRS)
    for path in candidates:
        if (path / "eng.traineddata").exists():
            return str(path)
    return None


def _try_ocr(page: fitz.Page) -> str:
    """扫描页 OCR：定位 tesseract 与语言包后识别整页文本，失败静默降级。"""
    try:
        _ensure_tesseract_on_path()
        tessdata = _ocr_tessdata()
        if tessdata:
            os.environ.setdefault("TESSDATA_PREFIX", tessdata)
        textpage = page.get_textpage_ocr(language=OCR_LANG, dpi=200, full=True, tessdata=tessdata)
        return page.get_text("text", textpage=textpage) or ""
    except Exception as exc:  # noqa: BLE001 - 未安装 tesseract 时静默降级
        logger.warning("扫描页 OCR 失败，保留图像层: %s", exc)
        return ""


def _ocr_dict_lines(page: fitz.Page, page_no: int) -> list[Line]:
    """用 OCR 文本页取回带真实坐标的行，避免把两栏文字按整页均分拼成一行。"""
    try:
        _ensure_tesseract_on_path()
        tessdata = _ocr_tessdata()
        textpage = page.get_textpage_ocr(language=OCR_LANG, dpi=200, full=True, tessdata=tessdata)
        raw = page.get_text("dict", textpage=textpage)
    except Exception as exc:  # noqa: BLE001 - 失败时回落到按行均分的旧方案
        logger.debug("OCR 行坐标获取失败 page=%s: %s", page_no, exc)
        return []
    lines: list[Line] = []
    for block in raw.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            text = normalize_text("".join(span.get("text", "") for span in line.get("spans", []))).strip()
            if not text:
                continue
            bbox = line.get("bbox") or (0, 0, 0, 0)
            height = max(float(bbox[3]) - float(bbox[1]), 6.0)
            lines.append(
                Line(
                    text=text,
                    bbox=(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])),
                    size=round(height * 0.72, 2),  # OCR 没有字号，用行高反推近似值
                    bold=False,
                    font="ocr",
                    page=page_no,
                )
            )
    return lines


def render_page_png(path: str | Path, page_no: int, dpi: int = 150) -> bytes:
    """把指定页渲染为 PNG，用于前端图像层与 bbox 高亮叠加。"""
    doc = fitz.open(path)
    try:
        page = doc[max(0, min(page_no - 1, doc.page_count - 1))]
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        return pix.tobytes("png")
    finally:
        doc.close()


def render_page_crop_png(
    path: str | Path, page_no: int, bbox: tuple[float, float, float, float], dpi: int = 1200
) -> bytes:
    """按 bbox 裁切单块并以高 DPI 渲染，供原文浮窗在 5× 下保持清晰。"""
    doc = fitz.open(path)
    try:
        page = doc[max(0, min(page_no - 1, doc.page_count - 1))]
        # 外扩 3pt：坐标轴标签与描边常压在 bbox 边界上，留白可避免裁切掉半条线
        rect = (fitz.Rect(*bbox) + (-3, -3, 3, 3)) & page.rect
        if rect.is_empty:
            rect = page.rect
        pix = page.get_pixmap(dpi=max(72, min(dpi, 1200)), clip=rect, alpha=False)
        return pix.tobytes("png")
    finally:
        doc.close()
