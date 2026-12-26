"""CSV / 表格 → Mermaid / TikZ 转换测试。"""

from __future__ import annotations

from app.core.visualize import parse_csv_text, to_mermaid, to_tikz


def test_parse_csv_text_handles_bom_and_semicolon() -> None:
    rows = parse_csv_text("\ufeff方法;准确率\nGNN;0.84\nBERT;0.89\n")
    assert rows == [["方法", "准确率"], ["GNN", "0.84"], ["BERT", "0.89"]]


def test_numeric_csv_to_mermaid_xychart() -> None:
    rows = parse_csv_text("模型,准确率\nGNN,0.842\nBERT,0.887\n")
    chart = to_mermaid(rows, "模型对比")
    assert chart.startswith("xychart-beta")
    assert 'title "模型对比"' in chart
    assert "bar [0.842, 0.887]" in chart


def test_numeric_csv_to_tikz_pgfplots() -> None:
    rows = parse_csv_text("模型,准确率\nGNN,0.842\nBERT,0.887\n")
    tex = to_tikz(rows, "模型对比")
    assert r"\begin{tikzpicture}" in tex
    assert r"\begin{axis}" in tex
    assert "ybar" in tex
    assert r"\addplot coordinates {(GNN,0.842) (BERT,0.887)};" in tex


def test_text_csv_to_flowchart() -> None:
    rows = parse_csv_text("阶段,职责\n检索,召回证据\n生成,组织回答\n")
    chart = to_mermaid(rows, "流程")
    assert chart.startswith("flowchart TD")
    assert "检索" in chart and "生成" in chart
