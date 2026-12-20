"""文本处理与稀疏检索（BM25）工具。

设计要点：
- 中英文混排场景下，英文按词切分，中日韩字符按「单字 + 二元组」切分，兼顾召回与精度；
- BM25 使用纯 numpy 实现，避免引入额外依赖，同时便于按分片维度增量更新。
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

_CJK = r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_WORD_RE = re.compile(rf"[a-zA-Z][a-zA-Z0-9_\-]*|\d+(?:\.\d+)?|[{_CJK}]")
_SENT_SPLIT_RE = re.compile(r"(?<=[。！？；])|(?<=[!?;])\s+|(?<=\.)\s+(?=[A-Z\u4e00-\u9fff])")
_WS_RE = re.compile(r"[ \t\u3000]+")

STOPWORDS = {
    "the",
    "a",
    "an",
    "of",
    "and",
    "or",
    "to",
    "in",
    "on",
    "for",
    "with",
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "as",
    "by",
    "at",
    "from",
    "that",
    "this",
    "these",
    "those",
    "it",
    "its",
    "we",
    "our",
    "you",
    "they",
    "their",
    "which",
    "can",
    "may",
    "的",
    "了",
    "和",
    "与",
    "及",
    "在",
    "是",
    "对",
    "中",
    "为",
    "等",
    "被",
    "把",
}


def is_cjk_char(ch: str) -> bool:
    return bool(re.match(rf"[{_CJK}]", ch))


_LIGATURES = {
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\ufb05": "st",
}


def normalize_text(text: str) -> str:
    """压缩空白、统一全角空格、还原连字（ﬁ → fi），便于分块与检索。"""
    text = text.replace("\u00ad", "")
    for ligature, repl in _LIGATURES.items():
        if ligature in text:
            text = text.replace(ligature, repl)
    text = _WS_RE.sub(" ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def normalize_title(title: str) -> str:
    """标题归一化：用于版本去重（arXiv v1 vs v7）与文献匹配。"""
    t = title.lower()
    t = re.sub(r"\([^)]*\)", " ", t)  # 去掉括号补充说明
    t = re.sub(r"[^a-z0-9\u4e00-\u9fff ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def tokenize(text: str) -> list[str]:
    """中英文混合分词，输出用于 BM25 的 token 列表。"""
    tokens: list[str] = []
    lowered = text.lower()
    raw = _WORD_RE.findall(lowered)
    cjk_run: list[str] = []

    def flush_cjk() -> None:
        if not cjk_run:
            return
        tokens.extend(cjk_run)
        tokens.extend("".join(pair) for pair in zip(cjk_run, cjk_run[1:], strict=False))
        cjk_run.clear()

    for tok in raw:
        if is_cjk_char(tok):
            cjk_run.append(tok)
        else:
            flush_cjk()
            if tok not in STOPWORDS:
                tokens.append(tok)
    flush_cjk()
    return [t for t in tokens if t.strip()]


QUESTION_WORDS = STOPWORDS | {
    "what",
    "which",
    "who",
    "whom",
    "whose",
    "when",
    "where",
    "why",
    "how",
    "does",
    "do",
    "did",
    "can",
    "could",
    "should",
    "would",
    "please",
    "tell",
    "give",
    "explain",
    "summarize",
    "list",
    "show",
    "compare",
    "extract",
    "build",
    "find",
    "return",
    "answer",
    "according",
    "based",
    "paper",
    "papers",
    "article",
    "document",
    "there",
    "their",
    "use",
    "used",
    "using",
    "report",
    "reports",
    "reported",
    "mention",
    "mentions",
    "need",
    "want",
    "know",
    "many",
    "much",
    "about",
    "between",
    "into",
    "over",
    "under",
    "more",
    "most",
    "some",
    "any",
    "all",
    "each",
    "other",
    "such",
}


def content_tokens(text: str) -> list[str]:
    """查询中的实词：去掉疑问词与通用动词，用于计算证据支撑度。"""
    return [tok for tok in tokenize(text) if tok not in QUESTION_WORDS and len(tok) > 1]


def has_cjk(text: str) -> bool:
    return any(is_cjk_char(ch) for ch in text)


def evidence_support(query: str, passages: list[str]) -> float:
    """证据支撑度：查询实词在给定原文片段中显式出现的比例（0~1）。

    用于识别「检索总能返回 top-k、但内容与问题无关」的超纲提问；
    跨语言问题（中文问英文库）不适用，由调用方跳过。
    """
    tokens = set(content_tokens(query))
    if not tokens:
        return 1.0
    corpus = set(tokenize(" ".join(passages)))
    return len(tokens & corpus) / len(tokens)


def split_sentences(text: str) -> list[str]:
    """按中英文标点切句，保留原顺序，用于溯源引用与 Future Work 提炼。"""
    parts = [p.strip() for p in _SENT_SPLIT_RE.split(text) if p and p.strip()]
    if not parts:
        return []
    return parts


def stable_id(prefix: str, *parts: object, size: int = 12) -> str:
    """内容寻址 ID：同样的输入必然得到同样的 ID，保证可复现。"""
    payload = "\u0001".join(str(p) for p in parts)
    digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()[:size]
    return f"{prefix}_{digest}" if prefix else digest


def truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


@dataclass
class BM25Index:
    """轻量 BM25 索引（Okapi BM25，k1/b 可调）。"""

    k1: float = 1.5
    b: float = 0.75
    doc_tokens: list[list[str]] = field(default_factory=list)
    df: dict[str, int] = field(default_factory=dict)
    avgdl: float = 0.0
    _tf: list[dict[str, int]] = field(default_factory=list)

    def build(self, docs: Iterable[list[str]]) -> BM25Index:
        self.doc_tokens = [list(d) for d in docs]
        self.df = {}
        self._tf = []
        for tokens in self.doc_tokens:
            tf: dict[str, int] = {}
            for tok in tokens:
                tf[tok] = tf.get(tok, 0) + 1
            self._tf.append(tf)
            for tok in tf:
                self.df[tok] = self.df.get(tok, 0) + 1
        total = sum(len(t) for t in self.doc_tokens)
        self.avgdl = total / len(self.doc_tokens) if self.doc_tokens else 0.0
        return self

    def score(self, query_tokens: list[str]) -> list[float]:
        n = len(self.doc_tokens)
        if n == 0:
            return []
        scores = [0.0] * n
        for tok in set(query_tokens):
            df = self.df.get(tok, 0)
            if df == 0:
                continue
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            for i, tf in enumerate(self._tf):
                freq = tf.get(tok, 0)
                if not freq:
                    continue
                dl = len(self.doc_tokens[i]) or 1
                denom = freq + self.k1 * (1 - self.b + self.b * dl / (self.avgdl or 1))
                scores[i] += idf * freq * (self.k1 + 1) / denom
        return scores
