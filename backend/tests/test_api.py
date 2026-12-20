"""引用图谱、版本去重、Future Work 与 API 冒烟测试。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_library
from app.core.agent import runtime as agent_runtime
from app.core.graph import build_graph, deduplicate, extract_future_work
from app.main import app
from app.schemas import Source

BACKEND = Path(__file__).resolve().parents[1]
PDF_DIR = BACKEND.parent / "pdf"


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def paper_ids(client: TestClient) -> list[str]:
    uploaded: list[str] = []
    for name in ("mutation_guided_tp_v1.pdf", "mutation_guided_tp_v7.pdf"):
        with (PDF_DIR / name).open("rb") as handle:
            response = client.post("/api/papers", files={"file": (name, handle, "application/pdf")})
        assert response.status_code == 200, response.text
        uploaded.append(response.json()["paper_id"])
    return uploaded


def test_health(client: TestClient) -> None:
    data = client.get("/api/health").json()
    assert data["status"] == "ok"
    assert data["llm_mode"] == "mock"


def test_meta_has_outline_and_counts(client: TestClient, paper_ids: list[str]) -> None:
    meta = client.get(f"/api/papers/{paper_ids[0]}").json()
    assert meta["page_count"] >= 2
    assert meta["outline"]
    assert meta["chunk_count"] > 0
    assert meta["reference_count"] >= 8


def test_page_blocks_and_image(client: TestClient, paper_ids: list[str]) -> None:
    page = client.get(f"/api/papers/{paper_ids[0]}/pages/1").json()
    assert page["width"] > 0 and page["height"] > 0
    assert page["blocks"]
    image = client.get(f"/api/papers/{paper_ids[0]}/pages/1/image?dpi=100")
    assert image.headers["content-type"] == "image/png"
    assert image.content[:4] == b"\x89PNG"


def test_references_endpoint(client: TestClient, paper_ids: list[str]) -> None:
    data = client.get(f"/api/papers/{paper_ids[0]}/references").json()
    assert len(data["references"]) >= 8
    assert data["mentions"]


def test_chat_stream_emits_ordered_events(client: TestClient, paper_ids: list[str]) -> None:
    events: list[tuple[str, dict]] = []
    with client.stream(
        "POST",
        "/api/chat/stream",
        json={
            "question": "哪篇论文在 Defects4J 上报告了 mutation score？",
            "paper_ids": paper_ids,
            "mode": "agent",
        },
    ) as response:
        assert response.status_code == 200
        event_name = ""
        for line in response.iter_lines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                events.append((event_name, json.loads(line.split(":", 1)[1].strip())))

    kinds = [kind for kind, _ in events]
    assert "plan" in kinds
    assert "sources" in kinds
    assert "token" in kinds
    assert kinds[-1] == "final"
    final = events[-1][1]
    assert final["sources_count"] > 0
    assert final["latency_ms"] >= 0
    answer = final["answer"]
    assert "[S1]" in answer


def test_graph_endpoint(client: TestClient, paper_ids: list[str]) -> None:
    data = client.get("/api/graph", params={"paper_ids": ",".join(paper_ids)}).json()
    assert data["nodes"] and data["edges"]
    total = sum(node["score"] for node in data["nodes"])
    assert 0.95 <= total <= 1.05  # PageRank 概率分布归一
    assert any(node["role"] for node in data["nodes"])
    # 介数中心性是识别桥接文献的关键指标，必须随节点一并返回
    assert all(0.0 <= node["betweenness"] <= 1.0 for node in data["nodes"])
    assert any(node["betweenness"] > 0 for node in data["nodes"])


def test_visualize_endpoint(client: TestClient, paper_ids: list[str]) -> None:
    data = client.post("/api/visualize", json={"paper_id": paper_ids[0], "target": "mermaid"}).json()
    assert data["target"] == "mermaid"
    assert data["content"].startswith(("xychart-beta", "flowchart"))


def test_export_markdown(client: TestClient, paper_ids: list[str]) -> None:
    response = client.get(f"/api/export/{paper_ids[0]}?format=md")
    assert response.status_code == 200
    assert "# Mutation-Guided" in response.text


def test_dedup_groups_same_paper_versions(paper_ids: list[str]) -> None:
    library = get_library()
    result = asyncio.run(deduplicate(library, paper_ids))
    assert result.scanned == 2
    assert result.groups, "v1 与 v7 应被识别为同源版本"
    diffs = result.groups[0].duplicates[0].diff_summary
    assert diffs
    # 差异说明必须落到具体章节/文献，而不是只报数量
    assert any(keyword in " ".join(diffs) for keyword in ("新增章节", "新增参考文献", "缺失章节"))


def test_future_work_extracted(paper_ids: list[str]) -> None:
    library = get_library()
    result = asyncio.run(extract_future_work(library, paper_ids))
    assert result.items
    assert all(item.quote for item in result.items)


def test_graph_marks_core_references(paper_ids: list[str]) -> None:
    library = get_library()
    graph = build_graph(library, paper_ids)
    assert any(node.kind == "external" for node in graph.nodes)
    assert graph.insights


class FakeToolCallingLLM:
    """两轮工具调用后结束，用于验证原生 Function Calling 主链路。"""

    live = True

    def __init__(self) -> None:
        self.round = 0
        self.last_messages: list[dict] = []

    async def complete_with_tools(self, messages: list[dict], tools: list[dict]) -> dict:
        assert tools
        self.round += 1
        self.last_messages = messages
        if self.round == 1:
            calls = [
                {
                    "id": "call_search",
                    "type": "function",
                    "function": {
                        "name": "search_literature",
                        "arguments": json.dumps({"query": "mutation score", "top_k": 3}),
                    },
                }
            ]
        elif self.round == 2:
            calls = [
                {
                    "id": "call_outline",
                    "type": "function",
                    "function": {"name": "paper_outline", "arguments": "{}"},
                }
            ]
        else:
            return {"role": "assistant", "content": "证据收集完成", "tool_calls": []}
        return {"role": "assistant", "content": "", "tool_calls": calls}


def test_native_function_calling_runs_multiple_rounds(
    paper_ids: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeToolCallingLLM()
    monkeypatch.setattr(agent_runtime, "get_llm", lambda: fake)

    async def collect() -> list[tuple[str, dict]]:
        return [
            (kind, payload)
            async for kind, payload in agent_runtime.run_agent(
                question="这篇论文的 mutation score 与章节结构是什么？",
                paper_ids=paper_ids,
                history=[],
                library=get_library(),
                mode="agent",
                top_k=3,
            )
        ]

    events = asyncio.run(collect())
    plans = [payload for kind, payload in events if kind == "plan"]
    assert fake.round == 3
    assert plans and all(payload["planner"] == "function_calling" for payload in plans)
    assert len(plans[-1]["steps"]) == 2
    assert all(step["status"] == "done" for step in plans[-1]["steps"])
    tool_messages = [msg for msg in fake.last_messages if msg.get("role") == "tool"]
    assert len(tool_messages) == 2
    assert events[-1][0] == "final"
    assert events[-1][1]["sources_count"] > 0


def test_tool_retry_succeeds_after_transient_failure() -> None:
    attempts = 0

    async def flaky_tool() -> dict:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise TimeoutError("temporary")
        return {"summary": "ok", "data": {}}

    result, used_attempts = asyncio.run(agent_runtime._invoke_with_retry(flaky_tool, {}))
    assert result["summary"] == "ok"
    assert used_attempts == 2


def test_tool_context_is_compressed() -> None:
    compact = agent_runtime._compact_tool_context({"summary": "large", "data": {"text": "x" * 10000}})
    assert len(compact) < 7000
    assert "truncated" in compact
    assert "data_preview" in compact


def test_verify_endpoint_scores_claims(client: TestClient, paper_ids: list[str]) -> None:
    library = get_library()
    record = library.get(paper_ids[0])
    assert record is not None
    chunk = next(item for item in record.chunks if "0.81" in item["text"])
    source = Source(
        chunk_id=chunk["chunk_id"],
        paper_id=record.meta.paper_id,
        paper_title=record.meta.title,
        page=chunk["page"],
        page_end=chunk["page_end"],
        bbox=chunk["bbox"],
        quote=chunk["text"],
        score=0.9,
        heading_path=chunk.get("heading_path", []),
    )

    answer = (
        "MTP reports a mutation score of 0.81 on Defects4J [S1].\n"
        "MTP reports a mutation score of 0.99 on Defects4J [S1].\n"
    )
    response = client.post(
        "/api/verify",
        json={"answer": answer, "sources": [source.model_dump()]},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["mode"] == "lexical"
    assert data["summary"]["total"] == 2
    statuses = [claim["status"] for claim in data["claims"]]
    assert "supported" in statuses
    assert "contradicted" in statuses
    assert all(claim["page"] for claim in data["claims"])


def test_out_of_domain_question_is_refused(client: TestClient, paper_ids: list[str]) -> None:
    events: list[tuple[str, dict]] = []
    with client.stream(
        "POST",
        "/api/chat/stream",
        json={
            "question": "What is the stock price of Tesla in 2026?",
            "paper_ids": paper_ids,
            "mode": "agent",
        },
    ) as response:
        assert response.status_code == 200
        event_name = ""
        for line in response.iter_lines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                events.append((event_name, json.loads(line.split(":", 1)[1].strip())))

    final = events[-1][1]
    # 检索会返回 top-k，但证据支撑度不足时必须按无证据拒答，而不是拿无关片段作答
    assert final["sources_count"] == 0
    assert "不足以回答" in final["answer"]
