"""引用图谱挖掘、版本去重与 Future Work 提炼。

- 图谱：以种子论文 + 其参考文献构建有向图，用 PageRank / 入度 / 介数中心性识别「基石文献」，
  用「被多篇种子共同引用（共被引）」识别领域交叉点；
- 去重：标题归一化 + 摘要向量相似度，识别 arXiv v1 vs v7 等同源版本，并给出差异摘要；
- Future Work：按语言学线索抽取 + 向量聚类去重，输出可执行研究方向。
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict

import networkx as nx
import numpy as np

from app.core.library import Library
from app.core.llm import LLMError, get_llm
from app.core.prompts import FUTURE_WORK_PROMPT
from app.schemas import (
    DedupGroup,
    DedupResponse,
    DuplicateMember,
    FutureWorkItem,
    FutureWorkResponse,
    GraphEdge,
    GraphNode,
    GraphResponse,
)
from app.utils.text import normalize_text, normalize_title, split_sentences, stable_id, tokenize, truncate

logger = logging.getLogger(__name__)

FUTURE_CUES = (
    "future work",
    "future research",
    "we leave",
    "left for future",
    "open question",
    "limitation",
    "we plan to",
    "further work",
    "future direction",
    "remains open",
    "未来工作",
    "后续工作",
    "局限",
    "有待进一步",
    "进一步研究",
)


def _arxiv_core(value: str | None) -> str:
    """提取 arXiv 号主体（去掉版本号），用于参考文献与库内论文的兜底匹配。"""
    match = re.match(r"\s*(\d{4}\.\d{4,5})", value or "")
    return match.group(1) if match else ""


def _title_tokens(text: str) -> set[str]:
    return {token for token in re.findall(r"[a-z0-9]+", text.lower()) if len(token) > 2}


def _titles_match(left: str, right: str) -> bool:
    """标题匹配：完全相同 / 包含关系 / 词集合高重叠，容忍副标题和标点差异。"""
    if not left or not right:
        return False
    if left == right or (len(left) > 25 and (left in right or right in left)):
        return True
    a, b = _title_tokens(left), _title_tokens(right)
    if len(a) < 4 or len(b) < 4:
        return False
    return len(a & b) / min(len(a), len(b)) >= 0.85


def build_graph(
    library: Library,
    paper_ids: list[str],
    metric: str = "pagerank",
    include_similarity: bool = True,
    similarity_threshold: float = 0.55,
) -> GraphResponse:
    """构建局域引用图谱并计算中心性指标。"""
    seeds = [pid for pid in paper_ids if library.get(pid)]
    if not seeds:
        return GraphResponse(metric=metric, insights=["未选择有效论文"])

    graph = nx.DiGraph()
    # 匹配范围是整个库而不是当前选中的种子：被引论文只要在库里，就能成为可跳转的「库内文献」节点
    library_titles = {pid: normalize_title(record.meta.title) for pid, record in library.papers.items()}
    library_arxiv = {pid: _arxiv_core(record.meta.arxiv_id) for pid, record in library.papers.items()}
    ref_index: dict[str, dict] = {}

    for pid in seeds:
        record = library.get(pid)
        graph.add_node(
            pid,
            label=truncate(record.meta.title, 80),
            kind="seed",
            year=record.meta.year,
            citations=0,
            paper_id=pid,
        )
        for ref in record.parsed.references:
            title = ref.get("title") or ref.get("raw", "")[:80]
            key = normalize_title(title) or ref["key"]
            matched_paper = None
            ref_arxiv = _arxiv_core(ref.get("arxiv_id"))
            for other_pid, norm_title in library_titles.items():
                if ref_arxiv and library_arxiv.get(other_pid) == ref_arxiv:
                    matched_paper = other_pid
                    break
                if _titles_match(key, norm_title):
                    matched_paper = other_pid
                    break
            node_id = matched_paper or stable_id("ref", key, size=10)
            if node_id not in graph:
                ref_index[node_id] = ref
                matched_record = library.get(matched_paper) if matched_paper else None
                label = truncate(matched_record.meta.title, 80) if matched_record else (truncate(title, 80) or "未知文献")
                graph.add_node(
                    node_id,
                    label=label,
                    kind="reference" if matched_paper else "external",
                    year=ref.get("year"),
                    citations=0,
                    paper_id=matched_paper,
                )
            if graph.has_edge(pid, node_id):
                graph[pid][node_id]["weight"] += 1.0
            else:
                graph.add_edge(pid, node_id, weight=1.0)
            graph.nodes[node_id]["citations"] = int(graph.nodes[node_id].get("citations", 0)) + 1

    if include_similarity and len(seeds) > 1:
        sims = _abstract_similarity(library, seeds)
        for i, a in enumerate(seeds):
            for j in range(i + 1, len(seeds)):
                b = seeds[j]
                sim = float(sims[i][j])
                if sim >= similarity_threshold:
                    for left, right in ((a, b), (b, a)):
                        if graph.has_edge(left, right):
                            continue  # 已有引用边时不覆盖，保留「引用」语义
                        graph.add_edge(left, right, weight=round(sim, 3), similar=True)

    pr = _pagerank(graph)
    undirected = graph.to_undirected()
    try:
        betweenness = (
            nx.betweenness_centrality(undirected, weight=None) if undirected.number_of_nodes() <= 400 else {}
        )
    except Exception:  # noqa: BLE001
        betweenness = {}

    nodes: list[GraphNode] = []
    for node_id, data in graph.nodes(data=True):
        kind = data.get("kind", "external")
        score = pr.get(node_id, 0.0)
        bridge = float(betweenness.get(node_id, 0.0))
        role = _classify_role(kind, data, score, bridge, pr)
        nodes.append(
            GraphNode(
                id=node_id,
                label=data.get("label", node_id),
                kind=kind if kind in ("seed", "reference", "external") else "external",
                score=round(float(score), 5),
                betweenness=round(bridge, 5),
                citations=int(data.get("citations", 0)),
                year=data.get("year"),
                paper_id=data.get("paper_id"),
                role=role,
            )
        )
    nodes.sort(key=lambda n: n.score, reverse=True)

    edges: list[GraphEdge] = []
    for source, target, data in graph.edges(data=True):
        edges.append(
            GraphEdge(
                source=source,
                target=target,
                kind="similar" if data.get("similar") else "cites",
                weight=round(float(data.get("weight", 1.0)), 3),
            )
        )

    return GraphResponse(
        nodes=nodes,
        edges=edges,
        metric=metric,
        seeds=seeds,
        insights=_graph_insights(library, graph, nodes, seeds),
    )


def _pagerank(
    graph: nx.DiGraph, alpha: float = 0.85, max_iter: int = 100, tol: float = 1e-8
) -> dict[str, float]:
    """带权 PageRank（numpy 幂迭代）。

    不调用 ``nx.pagerank``，因为其内部依赖 scipy；这里保持零额外依赖，
    便于评审环境一键部署。
    """
    nodes = list(graph.nodes())
    n = len(nodes)
    if n == 0:
        return {}
    index = {node: i for i, node in enumerate(nodes)}
    weights = np.zeros((n, n), dtype=np.float64)
    for source, target, data in graph.edges(data=True):
        weights[index[target], index[source]] += float(data.get("weight", 1.0) or 1.0)
    out_sum = weights.sum(axis=0)
    dangling = out_sum == 0
    transition = np.where(out_sum > 0, weights / np.where(out_sum > 0, out_sum, 1.0), 0.0)
    rank = np.full(n, 1.0 / n)
    for _ in range(max_iter):
        dangling_mass = rank[dangling].sum() / n
        updated = alpha * (transition @ rank + dangling_mass) + (1 - alpha) / n
        if np.abs(updated - rank).sum() < tol:
            rank = updated
            break
        rank = updated
    return {node: float(rank[index[node]]) for node in nodes}


def _classify_role(kind: str, data: dict, score: float, betweenness: float, pr: dict) -> str:
    if kind == "seed":
        if betweenness > 0.15:
            return "跨领域枢纽"
        if data.get("citations", 0) >= 2:
            return "基石文献"
        if score < 0.02:
            return "边缘交叉"
        return "核心论文"
    # 外部参考文献：介数高说明它连接了多个引用簇，是领域间的「桥接文献」
    if betweenness >= 0.12:
        return "桥接文献（介数中心性）"
    if data.get("citations", 0) >= 2:
        return "领域基石（共被引）"
    return "参考文献"


def _abstract_similarity(library: Library, paper_ids: list[str]) -> np.ndarray:
    """用离线字符 n-gram 向量近似摘要相似度，避免额外调用 Embedding API。"""
    from app.core.embeddings import Embedder

    embedder = Embedder()
    texts = []
    for pid in paper_ids:
        record = library.get(pid)
        abstract = record.meta.abstract or record.meta.title or ""
        texts.append(abstract[:2000])
    matrix = np.vstack([embedder._hash_embed(t) for t in texts])
    return matrix @ matrix.T


def _graph_insights(
    library: Library, graph: nx.DiGraph, nodes: list[GraphNode], seeds: list[str]
) -> list[str]:
    insights: list[str] = []
    seed_nodes = [n for n in nodes if n.kind == "seed"]
    external = [n for n in nodes if n.kind != "seed"]
    insights.append(
        f"本次图谱覆盖 {len(seed_nodes)} 篇种子论文、{len(external)} 篇参考文献，"
        f"共 {graph.number_of_edges()} 条引用关系。"
    )
    if seed_nodes:
        top = max(seed_nodes, key=lambda n: n.score)
        insights.append(
            f"PageRank 最高的种子文献：《{truncate(top.label, 60)}》（{top.score:.4f}，角色：{top.role}）。"
        )
    co_cited = sorted([n for n in external if n.citations >= 2], key=lambda n: n.citations, reverse=True)[:3]
    if co_cited:
        joined = "；".join(f"《{truncate(n.label, 40)}》(被引 {n.citations} 次)" for n in co_cited)
        insights.append(f"共被引次数最多的基石文献：{joined}，可作为领域必读入口。")
    bridges = sorted(
        [n for n in nodes if n.betweenness > 0 and n.kind != "seed"],
        key=lambda n: n.betweenness,
        reverse=True,
    )[:2]
    if bridges:
        joined = "；".join(f"《{truncate(n.label, 40)}》(介数 {n.betweenness:.3f})" for n in bridges)
        insights.append(f"介数中心性最高的桥接文献：{joined}，用于串联不同引用簇、发现跨领域交叉点。")
    return insights


# ---------------------------------------------------------------------- 版本去重
async def deduplicate(library: Library, paper_ids: list[str]) -> DedupResponse:
    """识别同源版本（如 arXiv v1 vs v7）与高度相似论文。"""
    records = [library.get(pid) for pid in paper_ids if library.get(pid)]
    n = len(records)
    if n < 2:
        return DedupResponse(groups=[], scanned=n)

    from app.core.embeddings import Embedder

    embedder = Embedder()
    titles = [normalize_title(r.meta.title) for r in records]
    vecs = np.vstack([embedder._hash_embed((r.meta.abstract or r.meta.title)[:2000]) for r in records])
    sim = vecs @ vecs.T

    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    from difflib import SequenceMatcher

    for i in range(n):
        for j in range(i + 1, n):
            title_ratio = SequenceMatcher(None, titles[i], titles[j]).ratio()
            same_arxiv = (
                records[i].meta.arxiv_id
                and records[j].meta.arxiv_id
                and records[i].meta.arxiv_id.split("v")[0] == records[j].meta.arxiv_id.split("v")[0]
            )
            if title_ratio >= 0.9 or float(sim[i][j]) >= 0.93 or same_arxiv:
                union(i, j)

    clusters: dict[int, list[int]] = defaultdict(list)
    for i in range(n):
        clusters[find(i)].append(i)

    groups: list[DedupGroup] = []
    for members in clusters.values():
        if len(members) < 2:
            continue
        ranked = sorted(
            members,
            key=lambda i: (
                records[i].meta.reference_count,
                records[i].meta.page_count,
                records[i].meta.size_bytes,
            ),
            reverse=True,
        )
        canonical_idx = ranked[0]
        canonical_rec = records[canonical_idx]
        dups: list[DuplicateMember] = []
        for idx in ranked[1:]:
            rec = records[idx]
            diffs = _diff_members(canonical_rec, rec)
            dups.append(
                DuplicateMember(
                    paper_id=rec.meta.paper_id,
                    title=rec.meta.title,
                    similarity=round(float(sim[canonical_idx][idx]), 4),
                    page_count=rec.meta.page_count,
                    year=rec.meta.year,
                    arxiv_id=rec.meta.arxiv_id,
                    diff_summary=diffs,
                )
            )
        groups.append(
            DedupGroup(
                canonical=DuplicateMember(
                    paper_id=canonical_rec.meta.paper_id,
                    title=canonical_rec.meta.title,
                    similarity=1.0,
                    page_count=canonical_rec.meta.page_count,
                    year=canonical_rec.meta.year,
                    arxiv_id=canonical_rec.meta.arxiv_id,
                    diff_summary=["作为主版本保留（参考文献数与页数最完整）"],
                ),
                duplicates=dups,
                reason="标题归一化相似度 ≥ 0.9 或摘要向量相似度 ≥ 0.93，判定为同源版本。",
            )
        )
    return DedupResponse(groups=groups, scanned=n)


def _diff_members(canonical, other) -> list[str]:
    diffs: list[str] = []
    page_delta = other.meta.page_count - canonical.meta.page_count
    if page_delta:
        diffs.append(f"页数 {'+' if page_delta > 0 else ''}{page_delta} 页")
    ref_delta = other.meta.reference_count - canonical.meta.reference_count
    if ref_delta:
        diffs.append(f"参考文献 {'+' if ref_delta > 0 else ''}{ref_delta} 条")

    # 章节级差异：给出具体新增/缺失的章节标题，而不是只报数量
    def section_titles(record) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for node in record.meta.outline:
            title = node.get("title", "") if isinstance(node, dict) else getattr(node, "title", "")
            if title:
                mapping[normalize_title(title)] = title
        return mapping

    sec_a = section_titles(canonical)
    sec_b = section_titles(other)
    added = [title for key, title in sec_b.items() if key not in sec_a]
    removed = [title for key, title in sec_a.items() if key not in sec_b]
    if added:
        diffs.append("新增章节：" + "、".join(truncate(t, 24) for t in added[:4]))
    if removed:
        diffs.append("缺失章节：" + "、".join(truncate(t, 24) for t in removed[:4]))

    # 参考文献条目级差异：列出新增文献标题，支撑「版本对比可复现性」判断
    def ref_titles(rec) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for ref in rec.parsed.references:
            title = ref.get("title") or ref.get("raw", "")
            key = normalize_title(title)
            if key:
                mapping[key] = title
        return mapping

    refs_a = ref_titles(canonical)
    refs_b = ref_titles(other)
    new_refs = [title for key, title in refs_b.items() if key not in refs_a]
    if new_refs:
        diffs.append("新增参考文献：" + "、".join(truncate(t, 30) for t in new_refs[:3]))

    if other.meta.arxiv_id and canonical.meta.arxiv_id and other.meta.arxiv_id != canonical.meta.arxiv_id:
        diffs.append(f"版本号 {other.meta.arxiv_id} → {canonical.meta.arxiv_id}")
    if not diffs:
        diffs.append("结构一致，差异主要来自排版与措辞")
    return diffs


# ---------------------------------------------------------------------- Future Work
async def extract_future_work(library: Library, paper_ids: list[str]) -> FutureWorkResponse:
    """抽取并聚类去重 Future Work / 局限性陈述。"""
    candidates: list[dict] = []
    for pid in paper_ids:
        record = library.get(pid)
        if not record:
            continue
        chunks = [
            c
            for c in record.chunks
            if any(
                re.search(r"future|limitation|conclusion|discussion|未来|局限|结论", h, re.IGNORECASE)
                for h in c.get("heading_path", [])
            )
        ]
        if not chunks:
            chunks = record.chunks[-6:]
        for chunk in chunks:
            for sent in split_sentences(chunk["text"]):
                lowered = sent.lower()
                if len(sent) < 30 or not any(cue in lowered for cue in FUTURE_CUES):
                    continue
                candidates.append(
                    {
                        "text": normalize_text(sent),
                        "paper_id": pid,
                        "paper_title": record.meta.title,
                        "page": chunk["page"],
                        "quote": truncate(chunk["text"], 320),
                        "chunk_id": chunk["chunk_id"],
                    }
                )

    if not candidates:
        return FutureWorkResponse(items=[], clusters={})

    # 在线模式用 LLM 提炼为「可执行研究方向」，离线模式保留原句
    llm = get_llm()
    if llm.live and len(candidates) <= 12:
        refined: list[dict] = []
        for cand in candidates:
            try:
                data = await llm.complete_json(
                    [
                        {"role": "system", "content": "你是严谨的科研助手，只输出 JSON。"},
                        {"role": "user", "content": FUTURE_WORK_PROMPT.format(text=cand["text"])},
                    ]
                )
                items = data.get("items") or []
                for item in items[:2]:
                    if isinstance(item, str) and len(item) >= 8:
                        refined.append({**cand, "text": item})
            except LLMError as exc:
                logger.debug("Future Work LLM 提炼失败，保留原句: %s", exc)
                refined.append(cand)
        candidates = refined or candidates

    # 向量聚类去重
    from app.core.embeddings import Embedder

    embedder = Embedder()
    vecs = np.vstack([embedder._hash_embed(c["text"]) for c in candidates])
    assigned = [-1] * len(candidates)
    clusters: dict[str, list[str]] = {}
    cluster_counter = 0
    for i in range(len(candidates)):
        if assigned[i] >= 0:
            continue
        cluster_key = f"cluster-{cluster_counter + 1}"
        assigned[i] = cluster_counter
        clusters.setdefault(cluster_key, []).append(candidates[i]["text"])
        for j in range(i + 1, len(candidates)):
            if assigned[j] >= 0:
                continue
            if float(vecs[i] @ vecs[j]) >= 0.72:
                assigned[j] = cluster_counter
                clusters[cluster_key].append(candidates[j]["text"])
        cluster_counter += 1

    items: list[FutureWorkItem] = []
    seen: dict[str, FutureWorkItem] = {}
    for idx, cand in enumerate(candidates):
        cid = f"cluster-{assigned[idx] + 1}"
        dedup_key = " ".join(sorted(set(tokenize(cand["text"])))[:12])
        if dedup_key in seen:
            seen[dedup_key].merged_from.append(cand["chunk_id"])
            continue
        item = FutureWorkItem(
            text=cand["text"],
            paper_id=cand["paper_id"],
            paper_title=cand["paper_title"],
            page=cand["page"],
            quote=cand["quote"],
            cluster=cid,
            dedup_key=dedup_key,
            merged_from=[],
        )
        seen[dedup_key] = item
        items.append(item)
    return FutureWorkResponse(items=items, clusters=clusters)
