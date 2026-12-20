"""PDF 解析与分块测试（使用脚本生成的测试用例，可离线运行）。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from app.core.chunker import build_chunks
from app.core.parser import parse_pdf

BACKEND = Path(__file__).resolve().parents[1]
PDF_DIR = BACKEND.parent / "pdf"


@pytest.fixture(scope="session", autouse=True)
def ensure_pdfs() -> None:
    if not (PDF_DIR / "mutation_guided_tp_v1.pdf").exists():
        subprocess.run([sys.executable, str(BACKEND / "scripts" / "make_sample_pdfs.py")], check=True)


@pytest.fixture(scope="session")
def parsed():
    return parse_pdf(PDF_DIR / "mutation_guided_tp_v1.pdf", "pap_test_v1")


def test_detects_two_column_and_title(parsed) -> None:
    assert parsed.two_column is True
    assert "Mutation-Guided" in parsed.title
    assert parsed.page_count >= 2


def test_outline_hierarchy(parsed) -> None:
    titles = [node["title"] for node in parsed.outline]
    assert any(t.startswith("1 Introduction") for t in titles)
    assert any(t.startswith("4 Experiments") for t in titles)
    assert all(1 <= node["level"] <= 4 for node in parsed.outline)
    # 论文标题本身不应出现在标题树里
    assert parsed.title not in titles


def test_outline_follows_reading_order(parsed) -> None:
    titles = [node["title"] for node in parsed.outline]
    intro = next(i for i, t in enumerate(titles) if t.startswith("1 Introduction"))
    method = next(i for i, t in enumerate(titles) if t.startswith("3 Method"))
    results = next(i for i, t in enumerate(titles) if "Results" in t)
    assert intro < method < results


def test_formula_line_not_treated_as_heading(parsed) -> None:
    headings = [block["text"] for block in parsed.blocks if block["type"] == "heading"]
    assert not any("=" in text for text in headings)


def test_references_parsed(parsed) -> None:
    assert len(parsed.references) >= 8
    assert parsed.references[0]["raw"]
    assert all(ref["key"] for ref in parsed.references)


def test_citation_mentions_have_anchors(parsed) -> None:
    assert len(parsed.mentions) >= 5
    for mention in parsed.mentions[:5]:
        assert mention["page"] >= 1
        assert len(mention["bbox"]) == 4


def test_table_extracted(parsed) -> None:
    tables = [block for block in parsed.blocks if block["type"] == "table"]
    assert tables, "应至少识别出 1 个表格"
    assert "Proj" in tables[0]["meta"].get("markdown", "")


def test_scanned_pdf_detected() -> None:
    scanned = parse_pdf(PDF_DIR / "mutation_guided_tp_v1_img.pdf", "pap_test_img")
    assert scanned.scanned is True
    assert scanned.warnings


def test_chunks_keep_traceability(parsed) -> None:
    chunks = build_chunks(parsed.blocks, "pap_test_v1", parsed.title)
    assert chunks
    for chunk in chunks[:10]:
        assert 1 <= chunk["page"] <= parsed.page_count
        assert chunk["page_end"] >= chunk["page"]
        assert len(chunk["bbox"]) == 4
        assert chunk["chunk_id"].startswith("chk_")
    assert any(chunk["heading_path"] for chunk in chunks)
