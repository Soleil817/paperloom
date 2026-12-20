"""用 OpenAlex 回填解析失败的参考文献题录。

只处理标题明显不可用的条目（空标题、作者串、机构/出版项），按原始文献字符串检索
OpenAlex，命中后用真实题名/年份/DOI 覆盖；OpenAlex 限流时自动改走 Crossref。
脚本手动运行，不参与离线入库流程。

用法：``python scripts/enrich_refs.py [paper_id ...]``
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings  # noqa: E402
from app.core.online import crossref_search, openalex_search  # noqa: E402

TOKEN_RE = re.compile(r"[a-z0-9]+")
MARKER_RE = re.compile(r"^\s*(?:\[\d+\]|\[[A-Za-z+]{2,6}\d{1,2}\]|\d+[\.\)])\s*")
STOP = {"the", "and", "for", "with", "from", "using", "via", "into", "its", "are", "was"}


def _tokens(text: str) -> set[str]:
    return {token for token in TOKEN_RE.findall(text.lower()) if len(token) > 2 and token not in STOP}


def _looks_like_names(text: str) -> bool:
    words = [word for word in text.replace(",", " ").split() if word.lower() != "and"]
    if not words or len(words) > 6:
        return False
    # 去掉 and 后再看有没有普通小写词：标题通常有，纯姓名串没有
    if re.search(r"[a-z]{3,}", re.sub(r"\band\b", " ", text)):
        return False
    return all(word[0].isupper() or re.fullmatch(r"[A-Z]\.?", word) for word in words)


def _needs_enrichment(ref: dict) -> bool:
    title = (ref.get("title") or "").strip()
    raw = (ref.get("raw") or "").strip()
    if len(title) < 8:
        return True
    if _looks_like_names(title):
        return True  # 作者串
    if raw.lower().startswith(title.lower()):
        return True  # 标题取到了条目开头（作者段）
    return bool(re.search(r"\b(inc|press|ltd|proceedings of|conference on)\b", title, re.IGNORECASE))


def _query_of(ref: dict) -> str:
    raw = MARKER_RE.sub("", ref.get("raw") or "")
    raw = re.sub(r"arXiv[:\s]*\S+", " ", raw, flags=re.IGNORECASE)
    parts = [part.strip(" ,;") for part in re.split(r"\.\s+", raw) if part.strip()]
    # 丢掉开头的作者段，用标题所在句子检索，命中率更高
    while parts and _looks_like_names(parts[0]):
        parts.pop(0)
    text = ". ".join(parts[:2])
    text = re.split(
        r"\b(?:In|Proceedings of)\s+(?:the\s+)?(?:Proceedings|Advances|International|Proc\.)", text
    )[0]
    return re.sub(r"\s+", " ", text).strip()[:200]


def _pick(raw: str, candidates: list[dict]) -> dict | None:
    raw_tokens = _tokens(raw)
    best: tuple[float, dict] | None = None
    for item in candidates:
        title = (item.get("title") or "").strip()
        tokens = _tokens(title)
        if len(tokens) < 2 or not title:
            continue
        recall = len(tokens & raw_tokens) / len(tokens)
        if recall < 0.9:  # 候选标题的词几乎都要能在原始条目里找到，防止张冠李戴
            continue
        if best is None or recall > best[0]:
            best = (recall, item)
    return best[1] if best else None


async def enrich_paper(path: Path) -> int:
    data = json.loads(path.read_text(encoding="utf-8"))
    refs = data.get("references") or []
    checked = changed = 0
    for ref in refs:
        if not _needs_enrichment(ref):
            continue
        query = _query_of(ref)
        if not query:
            continue
        checked += 1
        try:
            candidates = await openalex_search(query)
        except Exception as exc:  # noqa: BLE001 - 网络失败跳过，不影响本地数据
            print(f"  OpenAlex 失败 {query[:36]!r}: {exc}")
            candidates = []
        if not candidates:
            try:
                candidates = await crossref_search(query)  # OpenAlex 限流时改走 Crossref
            except Exception as exc:  # noqa: BLE001
                print(f"  Crossref 失败 {query[:36]!r}: {exc}")
                continue
        picked = _pick(query, candidates)
        if not picked:
            continue
        ref["title"] = picked.get("title") or ref.get("title")
        ref["year"] = picked.get("publication_year") or ref.get("year")
        doi = (picked.get("doi") or "").replace("https://doi.org/", "")
        if doi:
            ref["doi"] = doi
        changed += 1
        print(f"  ✓ {query[:36]!r} → {ref['title'][:56]}")
        await asyncio.sleep(0.8)  # 对公共接口保持低频
    if changed:
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    print(f"{path.parent.name}: 检查 {checked} 条，更新 {changed} 条")
    return changed


async def main() -> None:
    targets = sys.argv[1:]
    root = settings.papers_root
    total = 0
    for paper_dir in sorted(root.iterdir()) if root.exists() else []:
        if targets and paper_dir.name not in targets:
            continue
        parsed = paper_dir / "parsed.json"
        if parsed.exists():
            total += await enrich_paper(parsed)
    print(f"完成，共更新 {total} 条参考文献")


if __name__ == "__main__":
    asyncio.run(main())
