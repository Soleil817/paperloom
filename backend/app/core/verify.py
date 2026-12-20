"""逐句证据核验（claim-level verification）。

把最终回答拆成可独立核验的论断，逐条匹配检索原文并给出支撑状态：

- 离线模式：词面覆盖 + 数值一致性判定，零密钥也能演示；
- 在线模式：一次批量 LLM 判定（supported / weak / unsupported / contradicted），
  调用失败时自动降级到离线判定。

这是「抗幻觉」从宏观（引用覆盖率）走向微观（每条论断）的关键一步：
Guardrails 保证不出现无法溯源的引用，核验器进一步回答「这句话原文到底支不支持」。
"""

from __future__ import annotations

import json
import logging
import re

from app.core.llm import LLMError, get_llm
from app.core.prompts import CLAIM_VERIFY_PROMPT
from app.schemas import ClaimCheck, Source, VerifyResponse, VerifySummary
from app.utils.text import split_sentences, tokenize, truncate

logger = logging.getLogger(__name__)

CITE_RE = re.compile(r"\[S(\d+)\]")
NUMBER_RE = re.compile(r"\d+(?:\.\d+)?%?")
SKIP_PREFIXES = ("#", ">", "|", "```", "---")
SKIP_LINE_PREFIXES = ("建议", "说明", "提示", "注意", "基于检索原文", "以下为")
LOCATION_PREFIX_RE = re.compile(r"^《[^》]+》[^：]{0,48}：")
BULLET_RE = re.compile(r"^(?:[-*+]|\d+\.)\s+")
BOLD_LABEL_RE = re.compile(r"^\*\*(.+?)\*\*\s*")
CLAIM_MIN_CHARS = 12
NUMERIC_RATIO_LIMIT = 0.35
SUPPORT_STRONG = 0.6
SUPPORT_WEAK = 0.3
VALID_STATUSES = {"supported", "weak", "unsupported", "contradicted"}


def split_claims(answer: str, max_claims: int = 10) -> list[tuple[str, list[int]]]:
    """把 Markdown 回答拆成论断列表，返回 (论断文本, 显式引用编号)。"""
    text = re.sub(r"```[\s\S]*?```", " ", answer)
    claims: list[tuple[str, list[int]]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(SKIP_PREFIXES):
            continue
        if line.startswith(SKIP_LINE_PREFIXES):
            continue
        line = BULLET_RE.sub("", line)
        line = BOLD_LABEL_RE.sub(r"\1 ", line)
        if line.startswith(SKIP_LINE_PREFIXES):
            continue
        cited = [int(item) for item in CITE_RE.findall(line)]
        clean = CITE_RE.sub("", line).replace("`", " ").strip()
        # 离线回答的每条引用都带「《标题》p.1（章节）：」定位前缀，去掉后再核验正文
        clean = LOCATION_PREFIX_RE.sub("", clean).strip()
        for sentence in split_sentences(clean):
            sentence = sentence.strip(" -—·")
            if len(sentence) < CLAIM_MIN_CHARS:
                continue
            if not any(char.isalnum() for char in sentence):
                continue
            tokens = tokenize(sentence)
            numeric = sum(1 for token in tokens if NUMBER_RE.fullmatch(token))
            if tokens and numeric / len(tokens) >= NUMERIC_RATIO_LIMIT:
                continue  # 表格行等以数字为主的片段不是可核验论断
            claims.append((sentence, cited))
            if len(claims) >= max_claims:
                return claims
    return claims


def _numbers(text: str) -> set[str]:
    return set(NUMBER_RE.findall(text))


def _match_source(
    claim: str, sources: list[Source], cited: list[int]
) -> tuple[int | None, Source | None, float]:
    """返回 (来源序号, 来源, 词面覆盖度)；显式引用优先。"""
    tokens = set(tokenize(claim))
    if not tokens:
        return None, None, 0.0

    scores: dict[int, float] = {}
    for index, source in enumerate(sources, start=1):
        corpus = set(tokenize(f"{source.quote} {' '.join(source.heading_path or [])}"))
        scores[index] = len(tokens & corpus) / len(tokens)

    for index in cited:
        if 1 <= index <= len(sources) and scores.get(index, 0.0) >= SUPPORT_WEAK:
            return index, sources[index - 1], scores[index]

    best = max(scores, key=lambda key: scores[key], default=None)
    if best is None:
        return None, None, 0.0
    return best, sources[best - 1], scores[best]


def _numeric_conflict(claim_numbers: set[str], quote_numbers: set[str]) -> tuple[bool, str]:
    """同类型数字（百分比 / 小数 / 整数）在原文中出现但取值不同，判为数值冲突。"""
    missing = claim_numbers - quote_numbers
    if not missing:
        return False, ""

    def group(numbers: set[str], kind: str) -> set[str]:
        if kind == "pct":
            return {item for item in numbers if item.endswith("%")}
        return {item for item in numbers if "." in item and not item.endswith("%")}

    for kind in ("pct", "decimal"):
        claimed = group(claim_numbers, kind)
        if claimed and group(quote_numbers, kind) and (claimed & missing):
            return True, "论断中的数值与原文不一致"
    return False, ""


def _lexical_status(claim: str, source: Source | None, score: float) -> tuple[str, str]:
    """离线判定：词面覆盖为主，数值一致性优先。"""
    if source is None or score < SUPPORT_WEAK:
        return "unsupported", "未在检索原文中找到对应表述"

    claim_numbers = _numbers(claim)
    if claim_numbers:
        quote_numbers = _numbers(source.quote)
        conflict, reason = _numeric_conflict(claim_numbers, quote_numbers)
        if conflict:
            return "contradicted", reason
        if not quote_numbers:
            return "unsupported", "原文未给出该数值"

    if score >= SUPPORT_STRONG:
        return "supported", "原文覆盖了该论断的关键要素"
    return "weak", "仅部分要素匹配，建议点击证据人工核对"


async def _llm_statuses(claims: list[ClaimCheck], sources: list[Source]) -> dict[int, tuple[str, str]]:
    """一次批量 LLM 判定，避免逐句调用带来的延迟与成本。"""
    llm = get_llm()
    if not llm.live or not claims:
        return {}

    items = [
        {
            "id": check.id,
            "claim": truncate(check.claim, 400),
            "evidence": truncate(check.evidence, 700),
        }
        for check in claims
        if check.evidence
    ]
    if not items:
        return {}

    messages = [
        {"role": "system", "content": CLAIM_VERIFY_PROMPT},
        {"role": "user", "content": json.dumps({"items": items}, ensure_ascii=False)},
    ]
    try:
        data = await llm.complete_json(messages)
    except (LLMError, ValueError, TypeError) as exc:
        logger.warning("逐句核验的模型判定失败，降级离线判定: %s", exc)
        return {}

    results: dict[int, tuple[str, str]] = {}
    for item in data.get("results") or []:
        if not isinstance(item, dict):
            continue
        try:
            claim_id = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        status = str(item.get("status") or "").strip().lower()
        if status not in VALID_STATUSES:
            continue
        results[claim_id] = (status, str(item.get("reason") or "").strip())
    return results


async def verify_answer(answer: str, sources: list[Source], max_claims: int = 10) -> VerifyResponse:
    """逐句核验入口：返回每条论断的状态、证据与汇总统计。"""
    pairs = split_claims(answer, max_claims=max_claims)
    checks: list[ClaimCheck] = []
    for index, (claim, cited) in enumerate(pairs, start=1):
        source_index, source, score = _match_source(claim, sources, cited)
        status, reason = _lexical_status(claim, source, score)
        checks.append(
            ClaimCheck(
                id=index,
                claim=claim,
                status=status,
                score=round(score, 3),
                source_index=source_index,
                page=source.page if source else None,
                paper_title=source.paper_title if source else None,
                evidence=truncate(source.quote, 240) if source else "",
                reason=reason,
                cited=cited,
            )
        )

    model_results = await _llm_statuses(checks, sources)
    for check in checks:
        hit = model_results.get(check.id)
        if hit:
            check.status = hit[0]
            check.reason = hit[1] or check.reason

    summary = VerifySummary(
        total=len(checks),
        supported=sum(1 for check in checks if check.status == "supported"),
        weak=sum(1 for check in checks if check.status == "weak"),
        unsupported=sum(1 for check in checks if check.status == "unsupported"),
        contradicted=sum(1 for check in checks if check.status == "contradicted"),
    )
    return VerifyResponse(
        claims=checks,
        summary=summary,
        mode="llm" if model_results else "lexical",
    )
