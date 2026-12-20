"""逐句证据核验测试：论断拆解、词面/数值判定与 API 行为。"""

from __future__ import annotations

import asyncio

from app.core.verify import split_claims, verify_answer
from app.schemas import Source

QUOTE = (
    "MTP reports a mutation score of 0.81 on Defects4J at a 34% budget, "
    "while the coverage-based baseline reaches 0.69."
)


def _source(quote: str = QUOTE, page: int = 3) -> Source:
    return Source(
        chunk_id="chk_1",
        paper_id="pap_1",
        paper_title="Mutation-Guided Test Prioritization",
        page=page,
        page_end=page,
        bbox=[0.1, 0.2, 0.3, 0.4],
        quote=quote,
        score=0.9,
    )


def test_split_claims_filters_non_claims() -> None:
    answer = (
        "## 4 Experiments\n"
        "MTP reports a mutation score of 0.81 on Defects4J [S1].\n"
        "- It executes 34% of the original test suite [S2].\n"
        "```python\nprint('not a claim')\n```\n"
        "> 说明：离线抽取模式\n"
        "建议：换用更具体的术语后重试。\n"
    )
    claims = split_claims(answer)
    assert len(claims) == 2
    assert "mutation score" in claims[0][0]
    assert claims[0][1] == [1]
    assert claims[1][1] == [2]
    assert all("not a claim" not in text for text, _ in claims)


def test_verify_flags_supported_contradicted_and_unsupported() -> None:
    answer = (
        "MTP reports a mutation score of 0.81 on Defects4J at a 34% budget [S1].\n"
        "MTP reports a mutation score of 0.95 on Defects4J at a 34% budget [S1].\n"
        "The paper reports deployment at Google Cloud.\n"
    )
    result = asyncio.run(verify_answer(answer, [_source()]))
    assert result.mode == "lexical"
    statuses = [claim.status for claim in result.claims]
    assert statuses[0] == "supported"
    assert statuses[1] == "contradicted"
    assert statuses[2] == "unsupported"
    assert result.summary.total == 3
    assert result.summary.supported == 1
    assert result.summary.contradicted == 1
    assert result.summary.unsupported == 1
    assert result.claims[0].page == 3
    assert "[S1]" not in result.claims[0].claim


def test_verify_without_sources_marks_unsupported() -> None:
    result = asyncio.run(verify_answer("MTP reports a mutation score of 0.81 [S1].", []))
    assert result.claims
    assert all(claim.status == "unsupported" for claim in result.claims)
    assert result.summary.contradicted == 0
