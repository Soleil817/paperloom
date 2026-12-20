"""开放学术平台接入：arXiv 检索/全文导入 + OpenAlex 引用扩充。

只使用官方公开接口，不需要 API Key，也不做任何网页抓取。
"""

from __future__ import annotations

import asyncio
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)

ARXIV_API = "https://export.arxiv.org/api/query"
OPENALEX_API = "https://api.openalex.org"
CROSSREF_API = "https://api.crossref.org/works"
USER_AGENT = "PaperLoom/0.1 (academic demo; contact: local)"
TIMEOUT = 25.0

ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV_NS = "{http://arxiv.org/schemas/atom}"


@dataclass
class ArxivItem:
    arxiv_id: str
    title: str
    authors: list[str]
    year: int | None
    abstract: str
    pdf_url: str


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def parse_arxiv_feed(xml_text: str) -> list[ArxivItem]:
    """解析 arXiv Atom 响应；独立成函数便于单测。"""
    root = ET.fromstring(xml_text)
    items: list[ArxivItem] = []
    for entry in root.findall(f"{ATOM}entry"):
        raw_id = _clean(entry.findtext(f"{ATOM}id"))
        match = re.search(r"/([^/]+?)(?:v\d+)?$", raw_id)
        if not match:
            continue
        arxiv_id = match.group(1)
        pdf_url = ""
        for link in entry.findall(f"{ATOM}link"):
            if link.get("title") == "pdf" or link.get("type") == "application/pdf":
                pdf_url = link.get("href") or ""
        if not pdf_url:
            pdf_url = f"https://arxiv.org/pdf/{arxiv_id}"
        published = _clean(entry.findtext(f"{ATOM}published"))
        year = int(published[:4]) if published[:4].isdigit() else None
        authors = [
            _clean(node.findtext(f"{ATOM}name"))
            for node in entry.findall(f"{ATOM}author")
            if _clean(node.findtext(f"{ATOM}name"))
        ]
        items.append(
            ArxivItem(
                arxiv_id=arxiv_id,
                title=_clean(entry.findtext(f"{ATOM}title")),
                authors=authors,
                year=year,
                abstract=_clean(entry.findtext(f"{ATOM}summary")),
                pdf_url=pdf_url,
            )
        )
    return items


async def search_arxiv(query: str, limit: int = 8) -> list[ArxivItem]:
    params = {
        "search_query": f"all:{query}",
        "start": 0,
        "max_results": max(1, min(limit, 20)),
        "sortBy": "relevance",
    }
    headers = {"User-Agent": USER_AGENT}
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=headers, follow_redirects=True) as client:
        response = await client.get(ARXIV_API, params=params)
        response.raise_for_status()
        return parse_arxiv_feed(response.text)


async def arxiv_metadata(arxiv_id: str) -> ArxivItem | None:
    """按编号取权威题录，用于覆盖 PDF 水印/排版导致的解析偏差。"""
    params = {"id_list": arxiv_id, "max_results": 1}
    headers = {"User-Agent": USER_AGENT}
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=headers, follow_redirects=True) as client:
        response = await client.get(ARXIV_API, params=params)
        response.raise_for_status()
        items = parse_arxiv_feed(response.text)
    return items[0] if items else None


async def download_arxiv_pdf(arxiv_id: str, dest: Path, max_mb: int = 40) -> int:
    """下载 arXiv 全文 PDF，返回字节数；校验确实是 PDF。"""
    url = f"https://arxiv.org/pdf/{arxiv_id}"
    headers = {"User-Agent": USER_AGENT}
    size = 0
    async with (
        httpx.AsyncClient(timeout=TIMEOUT, headers=headers, follow_redirects=True) as client,
        client.stream("GET", url) as response,
    ):
        response.raise_for_status()
        with dest.open("wb") as handle:
            async for chunk in response.aiter_bytes(64 * 1024):
                size += len(chunk)
                if size > max_mb * 1024 * 1024:
                    raise ValueError(f"PDF 超过 {max_mb}MB 限制")
                handle.write(chunk)
    header = dest.read_bytes()[:5]
    if not header.startswith(b"%PDF"):
        dest.unlink(missing_ok=True)
        raise ValueError("下载内容不是有效 PDF")
    return size


def arxiv_doi(arxiv_id: str) -> str:
    return f"10.48550/arXiv.{arxiv_id.split('v')[0]}"


async def openalex_by_doi(doi: str) -> dict | None:
    async with httpx.AsyncClient(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}) as client:
        response = await client.get(f"{OPENALEX_API}/works/https://doi.org/{doi}")
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()


async def openalex_works(ids: list[str]) -> list[dict]:
    """批量获取 OpenAlex 作品元数据（用于展示外部参考文献）。"""
    if not ids:
        return []
    short = [item.rsplit("/", 1)[-1] for item in ids[:25]]
    params = {
        "filter": "openalex_id:" + "|".join(short),
        "per-page": str(len(short)),
        "select": "id,title,publication_year,cited_by_count,doi",
    }
    async with httpx.AsyncClient(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}) as client:
        response = await client.get(f"{OPENALEX_API}/works", params=params)
        response.raise_for_status()
        payload = response.json()
    return payload.get("results", [])


async def openalex_search(query: str, per_page: int = 5, retries: int = 3) -> list[dict]:
    """按自由文本检索 OpenAlex 作品，用于补全解析失败的参考文献题录。"""
    query = _clean(query)
    if not query:
        return []
    params = {
        "search": query[:220],
        "per-page": str(per_page),
        "select": "id,title,publication_year,doi",
    }
    for attempt in range(retries):
        async with httpx.AsyncClient(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}) as client:
            response = await client.get(f"{OPENALEX_API}/works", params=params)
        if response.status_code == 429 and attempt < retries - 1:
            await asyncio.sleep(2.0 * (attempt + 1))  # 公共接口限流时退避重试
            continue
        response.raise_for_status()
        payload = response.json()
        return payload.get("results", [])
    return []


async def crossref_search(query: str, per_page: int = 5) -> list[dict]:
    """Crossref 题录检索，作为 OpenAlex 限流时的备选来源。"""
    query = _clean(query)
    if not query:
        return []
    params = {
        "query.bibliographic": query[:220],
        "rows": str(per_page),
        "select": "title,issued,DOI",
    }
    async with httpx.AsyncClient(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}) as client:
        response = await client.get(CROSSREF_API, params=params)
        response.raise_for_status()
        items = response.json().get("message", {}).get("items", [])
    results: list[dict] = []
    for item in items:
        title = (item.get("title") or [""])[0]
        dates = (item.get("issued") or {}).get("date-parts") or [[None]]
        year = dates[0][0] if dates and dates[0] else None
        results.append({"title": title, "publication_year": year, "doi": item.get("DOI")})
    return results


async def enrich_references(doi: str, limit: int = 6) -> dict:
    """返回某 DOI 的被引数与高被引外部参考文献。"""
    work = await openalex_by_doi(doi)
    if not work:
        return {"available": False, "reason": "OpenAlex 未收录该 DOI"}
    work_ids = work.get("referenced_works") or []
    refs = await openalex_works(work_ids)
    refs.sort(key=lambda item: item.get("cited_by_count") or 0, reverse=True)
    return {
        "available": True,
        "doi": doi,
        "cited_by_count": work.get("cited_by_count"),
        "referenced_works_count": work.get("referenced_works_count") or len(work_ids),
        "top_references": [
            {
                "title": item.get("title") or "",
                "year": item.get("publication_year"),
                "cited_by_count": item.get("cited_by_count"),
                "doi": (item.get("doi") or "").replace("https://doi.org/", ""),
            }
            for item in refs
            if item.get("title")
        ][:limit],
    }
