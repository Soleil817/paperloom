"""文本工具与 BM25 检索测试。"""

from __future__ import annotations

from app.utils.text import (
    BM25Index,
    content_tokens,
    evidence_support,
    has_cjk,
    normalize_title,
    split_sentences,
    stable_id,
    tokenize,
)


def test_tokenize_mixed_language() -> None:
    tokens = tokenize("Mutation score 变异得分 for Defects4J")
    assert "mutation" in tokens
    assert "defects4j" in tokens
    assert "变" in tokens
    assert "变异" in tokens  # 中文二元组
    assert "the" not in tokenize("the score")


def test_stable_id_is_deterministic() -> None:
    assert stable_id("chk", "a", 1) == stable_id("chk", "a", 1)
    assert stable_id("chk", "a", 1) != stable_id("chk", "a", 2)


def test_normalize_title_strips_version_noise() -> None:
    a = normalize_title("Attention Is All You Need (v1)")
    b = normalize_title("attention is all you need")
    assert a == b


def test_bm25_ranks_relevant_document_first() -> None:
    docs = [
        tokenize("mutation score on Defects4J benchmark"),
        tokenize("image classification with convolutional networks"),
        tokenize("test prioritization with mutation guided ranking"),
    ]
    index = BM25Index().build(docs)
    scores = index.score(tokenize("mutation prioritization"))
    assert scores[2] == max(scores)
    assert scores[1] == 0


def test_split_sentences_handles_cjk_punctuation() -> None:
    sentences = split_sentences("第一句。第二句！Third one? 第四句")
    assert len(sentences) >= 4


def test_content_tokens_drop_question_words() -> None:
    tokens = content_tokens("What mutation score does MTP report on Defects4J?")
    assert "mutation" in tokens and "defects4j" in tokens
    assert "what" not in tokens and "does" not in tokens and "report" not in tokens


def test_evidence_support_separates_on_topic_from_out_of_scope() -> None:
    passages = ["MTP reports a mutation score of 0.81 on Defects4J at a 34% budget."]
    assert evidence_support("What mutation score does MTP report on Defects4J?", passages) >= 0.8
    assert evidence_support("What is the stock price of Example University in 2026?", passages) == 0.0
    assert has_cjk("哪篇论文报告了 mutation score？")
    assert not has_cjk("What mutation score?")
