"""Agent 运行时：原生 Function Calling / 规则规划 → 工具执行 → 溯源问答。

在线模型通过多轮 ``tool_calls`` 自主决定下一步；无密钥或协议不兼容时回退到
确定性任务规划。两种路径共用工具重试、上下文压缩、SSE 事件与抗幻觉 RAG。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator
from typing import Any

from app.config import settings
from app.core.agent.planner import make_plan
from app.core.agent.tools import AgentTools, tool_schemas
from app.core.library import Library
from app.core.llm import get_llm
from app.core.prompts import AGENT_LOOP_PROMPT
from app.core.rag import stream_answer
from app.schemas import ChatMessage, Source
from app.utils.text import evidence_support, has_cjk, stable_id, truncate

logger = logging.getLogger(__name__)

MAX_AGENT_ROUNDS = 4
MAX_TOOL_CALLS = 6
MAX_TOOL_ATTEMPTS = 2
MAX_TOOL_CONTEXT_CHARS = 6000

# 结构化工具的输出本身即结论（图谱/去重/未来工作/图表/翻译），
# 不依赖检索片段的字面重合，因此不做证据支撑度门限。
STRUCTURAL_TOOLS = {
    "citation_graph",
    "future_work",
    "compare_versions",
    "table_to_diagram",
    "translate_range",
}

TOOL_TITLES = {
    "search_literature": "混合检索：Dense + BM25 + RRF 融合",
    "paper_outline": "读取论文标题树，建立章节级定位",
    "read_page": "读取指定页原文并核对上下文",
    "citation_graph": "构建局域引用图谱并计算 PageRank / 共被引",
    "future_work": "抽取并聚类 Future Work / 局限性",
    "compare_versions": "语义去重：识别同源版本并生成差异摘要",
    "table_to_diagram": "将论文表格转换为 Mermaid / TikZ",
    "translate_range": "生成段落级中英对照译文",
}


def _valid_paper_ids(value: Any, fallback: list[str], library: Library) -> list[str]:
    candidates = value if isinstance(value, list) else fallback
    valid = [str(pid) for pid in candidates if library.get(str(pid))]
    return valid or [pid for pid in fallback if library.get(pid)]


def _normalize_args(
    tool: str,
    raw: dict,
    question: str,
    paper_ids: list[str],
    top_k: int,
    library: Library,
) -> dict:
    """约束模型给出的参数，防止越界访问论文范围或非法页码。"""
    args = dict(raw)
    if tool == "search_literature":
        args["query"] = str(args.get("query") or question)
        args["paper_ids"] = _valid_paper_ids(args.get("paper_ids"), paper_ids, library)
        try:
            args["top_k"] = max(1, min(20, int(args.get("top_k") or top_k)))
        except (TypeError, ValueError):
            args["top_k"] = top_k
        return args
    if tool in {"citation_graph", "future_work", "compare_versions"}:
        return {"paper_ids": _valid_paper_ids(args.get("paper_ids"), paper_ids, library)}

    paper_id = str(args.get("paper_id") or (paper_ids[0] if paper_ids else ""))
    if not library.get(paper_id) and paper_ids:
        paper_id = paper_ids[0]
    args["paper_id"] = paper_id
    if tool == "read_page":
        try:
            args["page"] = max(1, int(args.get("page") or 1))
        except (TypeError, ValueError):
            args["page"] = 1
    elif tool == "translate_range":
        try:
            args["page_from"] = max(1, int(args.get("page_from") or 1))
            args["page_to"] = max(args["page_from"], int(args.get("page_to") or args["page_from"]))
        except (TypeError, ValueError):
            args["page_from"], args["page_to"] = 1, 1
        lang = str(args.get("target_lang") or "zh")
        args["target_lang"] = lang if lang in {"zh", "en", "ja", "ko", "th", "yue", "it"} else "zh"
    elif tool == "table_to_diagram":
        args["target"] = "tikz" if str(args.get("target", "")).lower() == "tikz" else "mermaid"
    return args


async def _invoke_with_retry(handler: Any, args: dict) -> tuple[dict, int]:
    """单个工具失败最多重试一次，返回结果与实际执行次数。"""
    last_error: Exception | None = None
    for attempt in range(1, MAX_TOOL_ATTEMPTS + 1):
        try:
            return await handler(**args), attempt
        except Exception as exc:  # noqa: BLE001 - 工具异常转成步骤事件
            last_error = exc
            logger.warning("工具执行失败（第 %d 次）: %s", attempt, exc)
            if attempt < MAX_TOOL_ATTEMPTS:
                await asyncio.sleep(0.1)
    assert last_error is not None
    raise last_error


def _collect_result(
    tool: str,
    result: dict,
    artifacts: list[dict],
    insights: list[str],
    sources: list[Source],
) -> dict | None:
    data = result.get("data") or {}
    if tool == "search_literature":
        # 多轮检索时合并而非覆盖：后面的查询往往更聚焦，覆盖会丢掉
        # 首轮已召回的综述性片段（如摘要中的总体结论）。
        seen = {src.chunk_id for src in sources}
        for item in data.get("sources", []):
            chunk_id = str(item.get("chunk_id") or "")
            if chunk_id and chunk_id in seen:
                continue
            seen.add(chunk_id)
            sources.append(Source(**item))
        sources.sort(key=lambda src: src.score, reverse=True)
        del sources[12:]
    if tool == "read_page":
        # 显式读取的页面并入证据集，保证 Agent 读到的原文能参与最终作答与审查。
        seen = {src.chunk_id for src in sources}
        for item in data.get("page_sources", []):
            chunk_id = str(item.get("chunk_id") or "")
            if chunk_id and chunk_id in seen:
                continue
            seen.add(chunk_id)
            sources.append(Source(**item))
        sources.sort(key=lambda src: src.score, reverse=True)
        del sources[12:]
    for line in data.get("insights", []) or []:
        if isinstance(line, str):
            insights.append(line)
    artifact = result.get("artifact")
    if artifact:
        # 同一产物（例如重复调用 citation_graph）只保留一份，避免面板里出现重复代码块
        signature = (artifact.get("kind"), artifact.get("content"))
        if any((item.get("kind"), item.get("content")) == signature for item in artifacts):
            return None
        artifacts.append(artifact)
    return artifact


def _compact_tool_context(result: dict) -> str:
    """压缩写入模型上下文的工具结果；完整数据仍保留给前端与 RAG。"""
    data = result.get("data") or {}
    if "sources" in data:
        compact_sources = [
            {
                "paper_id": item.get("paper_id"),
                "paper_title": item.get("paper_title"),
                "page": item.get("page"),
                "heading_path": item.get("heading_path"),
                "quote": truncate(str(item.get("quote") or ""), 500),
            }
            for item in data.get("sources", [])[:6]
        ]
        return json.dumps({"summary": result.get("summary"), "sources": compact_sources}, ensure_ascii=False)
    payload = {"summary": result.get("summary"), "data": data}
    text = json.dumps(payload, ensure_ascii=False)
    if len(text) <= MAX_TOOL_CONTEXT_CHARS:
        return text
    return json.dumps(
        {
            "summary": result.get("summary"),
            "truncated": True,
            "data_preview": text[:MAX_TOOL_CONTEXT_CHARS],
        },
        ensure_ascii=False,
    )


async def _dynamic_tool_loop(
    question: str,
    paper_ids: list[str],
    history: list[ChatMessage],
    top_k: int,
    library: Library,
    tools: AgentTools,
    steps_state: list[dict],
    artifacts: list[dict],
    insights: list[str],
    sources: list[Source],
) -> AsyncGenerator[tuple[str, dict], None]:
    """原生 Function Calling 循环：模型每轮决定工具，结果压缩后回灌。"""
    llm = get_llm()
    scope = (
        ", ".join(f"{pid}: 《{library.get(pid).meta.title}》" for pid in paper_ids if library.get(pid))
        or "（当前论文库为空）"
    )
    messages: list[dict] = [{"role": "system", "content": AGENT_LOOP_PROMPT}]
    messages.extend({"role": msg.role, "content": truncate(msg.content, 1200)} for msg in history[-4:])
    messages.append({"role": "user", "content": f"论文范围：{scope}\n\n用户问题：{question}"})

    for _round in range(MAX_AGENT_ROUNDS):
        message = await llm.complete_with_tools(messages, tool_schemas())
        calls = message.get("tool_calls") or []
        if not calls:
            break
        messages.append(
            {
                "role": "assistant",
                "content": message.get("content") or "",
                "tool_calls": calls,
            }
        )

        for call in calls:
            call_id = str(call.get("id") or stable_id("call", str(len(steps_state)), size=8))
            function = call.get("function") or {}
            tool = str(function.get("name") or "")
            if len(steps_state) >= MAX_TOOL_CALLS:
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool or "unknown",
                        "content": "已达到本次工具调用预算，未执行。",
                    }
                )
                continue
            try:
                raw_args = json.loads(function.get("arguments") or "{}")
                if not isinstance(raw_args, dict):
                    raise ValueError("工具参数必须是 JSON 对象")
            except (json.JSONDecodeError, ValueError) as exc:
                raw_args = {}
                logger.warning("工具参数解析失败 %s: %s", tool, exc)

            args = _normalize_args(tool, raw_args, question, paper_ids, top_k, library)
            step_id = stable_id("fc", call_id, tool, size=8)
            title = TOOL_TITLES.get(tool, f"调用工具 {tool or 'unknown'}")
            steps_state.append(
                {"id": step_id, "title": title, "tool": tool, "status": "pending", "detail": ""}
            )
            state = steps_state[-1]
            yield "plan", {"planner": "function_calling", "steps": steps_state}
            yield "step", {"id": step_id, "status": "running", "detail": title}

            handler = getattr(tools, tool, None)
            if handler is None:
                state["status"] = "error"
                detail = f"未知工具 {tool}"
                state["detail"] = detail
                yield "step", {"id": step_id, "status": "error", "detail": detail}
                messages.append({"role": "tool", "tool_call_id": call_id, "name": tool, "content": detail})
                continue

            try:
                result, attempts = await _invoke_with_retry(handler, args)
            except Exception as exc:  # noqa: BLE001 - 单步失败不中断整个 Agent
                state["status"] = "error"
                detail = f"{type(exc).__name__}: {exc}（已重试 {MAX_TOOL_ATTEMPTS - 1} 次）"
                state["detail"] = detail
                yield "step", {"id": step_id, "status": "error", "detail": detail}
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": tool,
                        "content": json.dumps({"error": detail}, ensure_ascii=False),
                    }
                )
                continue

            detail = str(result.get("summary") or "完成")
            if attempts > 1:
                detail += f"（第 {attempts} 次执行成功）"
            state["status"] = "done"
            state["detail"] = detail
            artifact = _collect_result(tool, result, artifacts, insights, sources)
            if artifact:
                yield "artifact", artifact
            yield "step", {"id": step_id, "status": "done", "detail": detail}
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": tool,
                    "content": _compact_tool_context(result),
                }
            )
        if len(steps_state) >= MAX_TOOL_CALLS:
            break


def _apply_evidence_gate(question: str, sources: list[Source], used_tools: set[str]) -> list[Source]:
    """证据支撑度门限：无关片段不进 RAG，确保「检索不到就拒答」。

    检索天然会返回 top-k，若直接交给生成阶段，超纲问题也会"有据可依"地作答。
    这里要求查询实词在证据原文中有足够显式覆盖；跨语言提问（中文问英文库）
    与结构化工具结果不适用该门限。
    """
    if not sources or has_cjk(question) or (used_tools & STRUCTURAL_TOOLS):
        return sources
    support = evidence_support(
        question,
        [f"{src.quote} {' '.join(src.heading_path or [])}" for src in sources],
    )
    if support < settings.min_evidence_support:
        logger.info(
            "证据支撑度 %.2f 低于门限 %.2f，按无证据拒答：%s",
            support,
            settings.min_evidence_support,
            question,
        )
        return []
    return sources


def _structured_note(
    paper_ids: list[str],
    used_tools: set[str],
    library: Library,
) -> str | None:
    """结构化工具已产出结论时，生成确定性回答开头，替代「原文证据不足」的拒答。"""
    structural = sorted(used_tools & STRUCTURAL_TOOLS)
    if not structural:
        return None
    titles = "、".join(TOOL_TITLES.get(tool, tool) for tool in structural)
    lines = [f"**基于结构化工具结果回答**（{titles}）", ""]
    if "citation_graph" in structural and len(paper_ids) == 1:
        record = library.get(paper_ids[0])
        if record:
            lines.append(
                f"图谱范围：仅《{record.meta.title}》1 篇论文，节点为其参考文献，"
                "因此「基石文献」指该文引用次数最多的文献。"
            )
            lines.append("")
    lines.append("以下结论由论文数据直接计算得出，可回溯到右侧产物面板中的图谱与统计结果：")
    return "\n".join(lines)


async def run_agent(
    question: str,
    paper_ids: list[str],
    history: list[ChatMessage],
    library: Library,
    mode: str = "agent",
    top_k: int = 8,
) -> AsyncGenerator[tuple[str, dict], None]:
    started = time.perf_counter()
    tools = AgentTools(library)
    artifacts: list[dict] = []
    insights: list[str] = []
    sources: list[Source] = []
    used_tools: set[str] = set()
    paper_ids = paper_ids or [meta.paper_id for meta in library.list_meta()]

    if mode == "rag":
        sources = await library.search(question, paper_ids=paper_ids, top_k=top_k)
        sources = _apply_evidence_gate(question, sources, set())
        yield "sources", {"sources": [s.model_dump() for s in sources]}
    else:
        dynamic_steps: list[dict] = []
        if get_llm().live:
            try:
                async for kind, payload in _dynamic_tool_loop(
                    question,
                    paper_ids,
                    history,
                    top_k,
                    library,
                    tools,
                    dynamic_steps,
                    artifacts,
                    insights,
                    sources,
                ):
                    yield kind, payload
            except Exception as exc:  # noqa: BLE001 - 协议不兼容时降级到静态规划
                logger.warning("Function Calling 循环失败，回退任务规划: %s", exc)
        used_tools |= {str(step.get("tool")) for step in dynamic_steps if step.get("status") == "done"}

        # 动态循环未产生任何工具步骤时，走一次性规划（离线时即规则规划）。
        if not dynamic_steps:
            steps, planner = await make_plan(question, paper_ids, library)
            yield (
                "plan",
                {
                    "planner": planner,
                    "steps": [
                        {"id": s.id, "title": s.title, "tool": s.tool, "status": "pending"} for s in steps
                    ],
                },
            )
            for step in steps:
                yield "step", {"id": step.id, "status": "running", "detail": step.title}
                if not step.tool:
                    yield "step", {"id": step.id, "status": "skipped", "detail": "无需工具调用"}
                    continue
                handler = getattr(tools, step.tool, None)
                if handler is None:
                    yield "step", {"id": step.id, "status": "error", "detail": f"未知工具 {step.tool}"}
                    continue
                try:
                    result, attempts = await _invoke_with_retry(handler, step.args)
                except Exception as exc:  # noqa: BLE001 - 单步失败不影响整体链路
                    logger.exception("工具执行失败: %s", step.tool)
                    detail = f"{type(exc).__name__}: {exc}（已重试 {MAX_TOOL_ATTEMPTS - 1} 次）"
                    yield "step", {"id": step.id, "status": "error", "detail": detail}
                    continue
                detail = str(result.get("summary") or "完成")
                if attempts > 1:
                    detail += f"（第 {attempts} 次执行成功）"
                artifact = _collect_result(step.tool, result, artifacts, insights, sources)
                if artifact:
                    yield "artifact", artifact
                used_tools.add(str(step.tool))
                yield "step", {"id": step.id, "status": "done", "detail": detail}

        if not sources:
            sources = await library.search(question, paper_ids=paper_ids, top_k=top_k)
        sources = _apply_evidence_gate(question, sources, used_tools)
        yield "sources", {"sources": [s.model_dump() for s in sources]}

    final_payload: dict = {}
    structured_note = _structured_note(paper_ids, used_tools, library)
    async for kind, payload in stream_answer(question, sources, history, structured_note=structured_note):
        if kind == "token":
            yield "token", payload
        elif kind == "final":
            final_payload = payload

    answer = final_payload.get("answer", "")
    if insights:
        answer += "\n\n**Agent 结构化洞察**\n" + "\n".join(f"- {line}" for line in insights[:6])
    if artifacts:
        kinds = "、".join(sorted({a["kind"] for a in artifacts}))
        answer += f"\n\n> 已生成可视化产物：{kinds}（见右侧产物面板，可直接复制 Mermaid / TikZ 源码）。"

    yield (
        "final",
        {
            "answer": answer,
            "guardrails": final_payload.get("guardrails", {}),
            "artifacts": artifacts,
            "insights": insights,
            "sources_count": len(sources),
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "answer_preview": truncate(answer, 160),
        },
    )
