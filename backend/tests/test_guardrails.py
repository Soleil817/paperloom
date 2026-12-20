"""抗幻觉 Guardrails 与图表转换测试。"""

from __future__ import annotations

import asyncio

from app.core import rag
from app.core.guardrails import validate_citations
from app.core.visualize import parse_table, to_mermaid, to_tikz
from app.schemas import Source


def _source(page: int = 1, quote: str = "mutation score 0.81") -> Source:
    return Source(
        chunk_id=f"chk_{page}",
        paper_id="pap_1",
        paper_title="Mutation-Guided Test Prioritization",
        page=page,
        page_end=page,
        bbox=[52.0, 170.0, 543.0, 233.0],
        quote=quote,
        score=0.9,
        retriever="hybrid",
        heading_path=["4 Experiments"],
    )


def test_unknown_citation_removed() -> None:
    answer = "- 结论 A [S1]\n- 结论 B [S9]"
    cleaned, report = validate_citations(answer, [_source()])
    assert "[S9]" not in cleaned
    assert "[S1]" in cleaned
    assert report.unknown_citations == ["S9"]
    assert any("无法溯源" in w for w in report.warnings)


def test_full_citation_coverage_passes() -> None:
    answer = "- 结论 A [S1]\n- 结论 B [S1]"
    _, report = validate_citations(answer, [_source()])
    assert report.citation_coverage == 1.0
    assert report.warnings == []


def test_low_coverage_warns() -> None:
    answer = "这一段没有任何引用标注。\n- 结论 B [S1]"
    _, report = validate_citations(answer, [_source()])
    assert report.citation_coverage <= 0.5
    assert report.warnings


def test_numeric_table_to_mermaid_chart() -> None:
    rows = [["Proj", "MS"], ["Lang", "0.83"], ["Chart", "0.79"]]
    mermaid = to_mermaid(rows)
    assert mermaid.startswith("xychart-beta")
    assert "bar [0.83, 0.79]" in mermaid


def test_numeric_table_to_tikz_axis() -> None:
    rows = [["Proj", "MS"], ["Lang", "0.83"], ["Chart", "0.79"]]
    tikz = to_tikz(rows)
    assert "\\begin{axis}" in tikz
    assert "(Lang,0.83)" in tikz


def test_text_table_to_flowchart_and_latex_table() -> None:
    rows = [["方法", "优点"], ["MTP", "无额外基础设施"]]
    assert to_mermaid(rows).startswith("flowchart")
    assert "\\begin{tabular}" in to_tikz(rows)


def test_markdown_table_parsed_from_block() -> None:
    block = {"text": "| A | B |\n| --- | --- |\n| 1 | 2 |", "meta": {}}
    rows = parse_table(block)
    assert rows == [["A", "B"], ["1", "2"]]


def test_tex_special_chars_escaped() -> None:
    rows = [["name", "note"], ["a_b", "50% & more"]]
    tikz = to_tikz(rows)
    assert "\\_" in tikz
    assert "\\%" in tikz
    assert "\\&" in tikz


class FakeRepairLLM:
    live = True

    def __init__(self, repaired: str) -> None:
        self.repaired = repaired
        self.complete_calls = 0

    async def stream(self, messages: list[dict], temperature: float | None = None):
        yield "这段生成回答没有任何引用。"

    async def complete(self, messages: list[dict], temperature: float | None = None) -> str:
        self.complete_calls += 1
        return self.repaired

    async def complete_json(self, messages: list[dict]) -> dict:
        return {"answerable": True, "missing": ""}


def test_live_answer_repair_restores_citation_coverage(monkeypatch) -> None:
    fake = FakeRepairLLM("MTP 报告的 mutation score 为 0.81 [S1]。")
    monkeypatch.setattr(rag, "get_llm", lambda: fake)

    async def collect() -> list[tuple[str, dict]]:
        return [(kind, payload) async for kind, payload in rag.stream_answer("实验结果？", [_source()])]

    events = asyncio.run(collect())
    final = events[-1][1]
    assert fake.complete_calls == 1
    assert final["answer"].endswith("[S1]。")
    assert final["guardrails"]["coverage"] == 1.0
    assert "引用约束修复" in "".join(final["guardrails"]["warnings"])


def test_live_unanswerable_question_is_refused(monkeypatch) -> None:
    fake = FakeRepairLLM("不应出现")

    async def judge(messages: list[dict]) -> dict:
        return {"answerable": False, "missing": "论文未给出该客户的部署信息"}

    monkeypatch.setattr(fake, "complete_json", judge)
    monkeypatch.setattr(rag, "get_llm", lambda: fake)

    async def collect() -> list[tuple[str, dict]]:
        return [
            (kind, payload) async for kind, payload in rag.stream_answer("这篇论文的客户是谁？", [_source()])
        ]

    events = asyncio.run(collect())
    final = events[-1][1]
    assert "不足以回答" in final["answer"]
    assert final["guardrails"]["coverage"] == 0.0
    assert "可回答性" in "".join(final["guardrails"]["warnings"])
    assert fake.complete_calls == 0  # 审查未通过时不应继续生成


def test_live_answer_hard_gate_falls_back_to_evidence(monkeypatch) -> None:
    fake = FakeRepairLLM("修复后仍然没有引用。")
    monkeypatch.setattr(rag, "get_llm", lambda: fake)

    async def collect() -> list[tuple[str, dict]]:
        return [(kind, payload) async for kind, payload in rag.stream_answer("实验结果？", [_source()])]

    events = asyncio.run(collect())
    final = events[-1][1]
    assert "离线抽取模式" in final["answer"]
    assert "[S1]" in final["answer"]
    assert "覆盖率门限" in "".join(final["guardrails"]["warnings"])
