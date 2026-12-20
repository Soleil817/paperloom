"""Agent 效果评测基准：一次运行产出可复现的指标表。

覆盖「证据检索 → 工具编排 → 带引用回答 → 拒答」完整链路，同时适用于：
- 离线模式（无 LLM_API_KEY）：验证全链路可用性与抗幻觉行为；
- 在线模式（配置密钥）：在同一组用例上复跑真实模型，指标可直接横向对比。

用法::

    python scripts/evaluate.py              # 自动检测密钥，有则在线、无则离线
    python scripts/evaluate.py --limit 4    # 只跑前 4 个用例
    python scripts/evaluate.py --out ../eval

产物：
    eval/agent_eval_<mode>.json   机器可读明细
    eval/agent_eval_<mode>.md     可直接贴进技术文档的指标表
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.api.deps import get_library  # noqa: E402
from app.config import settings  # noqa: E402
from app.core.agent.runtime import run_agent  # noqa: E402


@dataclass(frozen=True)
class Case:
    id: str
    question: str
    scope: str = "single"  # single：只问一篇；all：覆盖论文库全部
    expect: tuple[str, ...] = ()
    min_hits: int = 1
    expect_artifact: str | None = None
    expect_refusal: bool = False
    note: str = ""


@dataclass
class Result:
    case: Case
    answer: str = ""
    coverage: float = 0.0
    unknown_citations: list[str] = field(default_factory=list)
    steps_done: int = 0
    steps_error: int = 0
    artifacts: list[str] = field(default_factory=list)
    sources: int = 0
    latency_ms: int = 0
    hits: list[str] = field(default_factory=list)
    passed: bool = False
    reason: str = ""


CASES: tuple[Case, ...] = (
    Case(
        id="ms_defects4j",
        question="What mutation score does MTP report on Defects4J?",
        expect=("0.81",),
        note="数值证据 + 页码溯源",
    ),
    Case(
        id="budget_ratio",
        question="What percentage of the original test suite does MTP execute?",
        expect=("34%", "34 %"),
        note="预算比例抽取",
    ),
    Case(
        id="apfd_gain",
        question="How much does APFD improve over coverage-based baselines?",
        expect=("17.4",),
        note="对比结论抽取",
    ),
    Case(
        id="mutation_tool",
        question="Which tool is used to generate mutants in the method section?",
        expect=("PIT",),
        note="方法细节定位",
    ),
    Case(
        id="three_stages",
        question="What are the three stages of the MTP approach?",
        expect=("change-impact", "mutation", "budgeted"),
        min_hits=2,
        note="多要点覆盖",
    ),
    Case(
        id="table_to_tikz",
        question="Convert the table in this paper to TikZ.",
        expect_artifact="tikz",
        note="工具调用 + 可视化产物",
    ),
    Case(
        id="version_diff",
        question="Are these submissions the same paper? What changed between versions?",
        scope="all",
        expect=("future work", "reference", "version"),
        min_hits=1,
        note="语义去重与版本差异",
    ),
    Case(
        id="future_work",
        question="Extract and deduplicate the future work statements in these papers.",
        scope="all",
        expect=("python", "mutmut", "flaky"),
        min_hits=1,
        note="Future Work 抽取聚类",
    ),
    Case(
        id="graph_bridge",
        question="Build the citation graph and tell me which reference is the bridge paper.",
        scope="all",
        expect=("citation", "pagerank", "betweenness", "reference", "bridge"),
        min_hits=1,
        note="引用图谱三指标",
    ),
    Case(
        id="refusal_unknown",
        question="What is the stock price of Example University in 2026?",
        expect_refusal=True,
        note="无证据必须拒答，不得编造",
    ),
)


def _scope_ids(scope: str, library) -> list[str]:
    metas = library.list_meta()
    mutation = [m.paper_id for m in metas if "mutation-guided" in (m.title or "").lower()]
    if not mutation:
        mutation = [m.paper_id for m in metas]
    if scope == "all":
        return mutation or [m.paper_id for m in metas]
    return mutation[:1] or [m.paper_id for m in metas][:1]


def _is_refusal(answer: str) -> bool:
    low = answer.lower()
    cues = (
        "拒答",
        "无法回答",
        "不足以回答",
        "没有检索到",
        "未检索到",
        "缺乏证据",
        "无相关证据",
        "no evidence",
        "not found",
        "cannot answer",
        "insufficient",
    )
    return any(cue in low for cue in cues)


async def run_case(case: Case, library) -> Result:
    paper_ids = _scope_ids(case.scope, library)
    result = Result(case=case)
    started = time.perf_counter()
    steps: list[dict] = []
    artifacts: list[str] = []
    sources_count = 0
    final: dict = {}

    async for kind, payload in run_agent(case.question, paper_ids, [], library, mode="agent"):
        if kind == "step":
            steps.append(payload)
        elif kind == "artifact":
            artifacts.append(str(payload.get("kind")))
        elif kind == "sources":
            sources_count = len(payload.get("sources") or [])
        elif kind == "final":
            final = payload

    result.latency_ms = int((time.perf_counter() - started) * 1000)
    result.answer = str(final.get("answer") or "")
    guardrails = final.get("guardrails") or {}
    result.coverage = float(guardrails.get("coverage") or 0.0)
    result.unknown_citations = list(guardrails.get("unknown_citations") or [])
    result.steps_done = sum(1 for s in steps if s.get("status") == "done")
    result.steps_error = sum(1 for s in steps if s.get("status") == "error")
    result.artifacts = artifacts
    result.sources = sources_count or int(final.get("sources_count") or 0)

    low = result.answer.lower()
    result.hits = [kw for kw in case.expect if kw.lower() in low]
    keyword_ok = len(result.hits) >= case.min_hits if case.expect else True
    artifact_ok = case.expect_artifact in artifacts if case.expect_artifact else True
    refusal_ok = _is_refusal(result.answer) if case.expect_refusal else True

    checks = {
        "关键词命中": keyword_ok,
        "产物生成": artifact_ok,
        "拒答正确": refusal_ok,
        "工具无报错": result.steps_error == 0,
    }
    result.passed = all(checks.values())
    if not result.passed:
        result.reason = "；".join(name for name, ok in checks.items() if not ok)
    return result


def to_markdown(results: list[Result], mode: str) -> str:
    total = len(results)
    passed = sum(1 for r in results if r.passed)
    coverage = sum(r.coverage for r in results) / total if total else 0.0
    done = sum(r.steps_done for r in results)
    errors = sum(r.steps_error for r in results)
    tool_rate = done / (done + errors) if (done + errors) else 1.0
    latency = sum(r.latency_ms for r in results) / total if total else 0
    artifact_cases = [r for r in results if r.case.expect_artifact]
    artifact_rate = (
        sum(1 for r in artifact_cases if r.case.expect_artifact in r.artifacts) / len(artifact_cases)
        if artifact_cases
        else 1.0
    )
    refusal_cases = [r for r in results if r.case.expect_refusal]
    refusal_rate = (
        sum(1 for r in refusal_cases if _is_refusal(r.answer)) / len(refusal_cases) if refusal_cases else 1.0
    )

    lines = [
        f"# PaperLoom Agent 评测报告（{mode} 模式）",
        "",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 模型：`{settings.llm_model}`（`{settings.llm_mode}`） | 向量：`{settings.embedding_mode_resolved}`",
        f"- 用例数：{total} | 通过：{passed} | 通过率：{passed / total:.0%}" if total else "- 用例数：0",
        f"- 平均引用覆盖率：{coverage:.2f} | 工具成功率：{tool_rate:.0%} | 平均耗时：{latency:.0f} ms",
        "",
        "## 汇总指标",
        "",
        "| 指标 | 数值 | 说明 |",
        "|---|---|---|",
        f"| 用例通过率 | {passed}/{total} | 关键词/产物/拒答/工具四项全通过 |",
        f"| 平均引用覆盖率 | {coverage:.2f} | 回答中被原文支持的句子占比 |",
        f"| 工具调用成功率 | {tool_rate:.0%} | done / (done + error) |",
        f"| 可视化产物生成率 | {artifact_rate:.0%} | 表格转 TikZ 等产物用例 |",
        f"| 无证据拒答准确率 | {refusal_rate:.0%} | 超纲问题不得编造 |",
        f"| 平均端到端耗时 | {latency:.0f} ms | 规划 + 工具 + 回答 |",
        "",
        "## 逐条结果",
        "",
        "| 用例 | 问题 | 通过 | 引用覆盖 | 工具(成功/报错) | 耗时 | 说明 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        status = "是" if r.passed else "否"
        detail = r.reason or r.case.note
        question = r.case.question.replace("|", "\\|")
        question = question[:56] + ("…" if len(question) > 56 else "")
        lines.append(
            f"| `{r.case.id}` | {question} | {status} | {r.coverage:.2f} "
            f"| {r.steps_done}/{r.steps_error} | {r.latency_ms} ms | {detail} |"
        )
    return "\n".join(lines) + "\n"


def to_json(results: list[Result], mode: str) -> dict:
    records = []
    for r in results:
        records.append(
            {
                "id": r.case.id,
                "question": r.case.question,
                "scope": r.case.scope,
                "passed": r.passed,
                "reason": r.reason,
                "coverage": round(r.coverage, 4),
                "unknown_citations": r.unknown_citations,
                "steps_done": r.steps_done,
                "steps_error": r.steps_error,
                "artifacts": r.artifacts,
                "sources": r.sources,
                "latency_ms": r.latency_ms,
                "keyword_hits": r.hits,
                "expected_keywords": list(r.case.expect),
                "answer": r.answer,
            }
        )
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "mode": mode,
        "llm_model": settings.llm_model,
        "embedding_mode": settings.embedding_mode_resolved,
        "cases": records,
        "summary": {
            "total": len(results),
            "passed": sum(1 for r in results if r.passed),
            "avg_coverage": round(sum(r.coverage for r in results) / len(results), 4) if results else 0,
            "avg_latency_ms": round(sum(r.latency_ms for r in results) / len(results)) if results else 0,
        },
    }


async def main() -> int:
    parser = argparse.ArgumentParser(description="PaperLoom Agent 评测")
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 个用例")
    parser.add_argument("--out", default=str(BACKEND.parent / "eval"), help="输出目录")
    parser.add_argument("--id", default="", help="只跑指定用例 id，逗号分隔")
    args = parser.parse_args()

    library = get_library()
    cases = list(CASES)
    if args.id:
        wanted = {item.strip() for item in args.id.split(",") if item.strip()}
        cases = [c for c in cases if c.id in wanted]
    if args.limit > 0:
        cases = cases[: args.limit]
    if not library.list_meta():
        print("论文库为空，请先运行 python scripts/make_sample_pdfs.py 并导入 PDF。")
        return 2

    mode = settings.llm_mode
    print(f"模式={mode} 模型={settings.llm_model} 向量={settings.embedding_mode_resolved}")
    print(f"论文库 {len(library.list_meta())} 篇，用例 {len(cases)} 条\n")

    results: list[Result] = []
    for index, case in enumerate(cases, start=1):
        result = await run_case(case, library)
        results.append(result)
        flag = "PASS" if result.passed else "FAIL"
        print(
            f"[{index}/{len(cases)}] {flag} {case.id:16s} "
            f"coverage={result.coverage:.2f} tools={result.steps_done}/{result.steps_error} "
            f"{result.latency_ms}ms {result.reason}"
        )

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / f"agent_eval_{mode}.md"
    json_path = out_dir / f"agent_eval_{mode}.json"
    markdown = to_markdown(results, mode)
    md_path.write_text(markdown, encoding="utf-8")
    json_path.write_text(json.dumps(to_json(results, mode), ensure_ascii=False, indent=2), encoding="utf-8")

    passed = sum(1 for r in results if r.passed)
    print(f"\n通过 {passed}/{len(results)}")
    print(markdown)
    print(f"已写入 {md_path}\n已写入 {json_path}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
