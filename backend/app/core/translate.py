"""多语种段落级对照翻译（任意两种支持语言互译）。

前端以「原文段落 bbox ↔ 译文段落」一一对应实现联动滚动：
- 在线模式调用 LLM 逐段翻译并落盘缓存（同段同语言不重复计费）；
- 离线模式读取演示语料 fixtures，保证无密钥时也能展示对照联动的交互。

语言检测是轻量脚本判定：先看假名 / 谚文 / 泰文 / 汉字占比，再用意大利语
特征词兜底；解析器本身不输出语言标签，这样可以避免依赖模型。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from pathlib import Path

from app.config import settings
from app.core.llm import LLMError, get_llm
from app.core.prompts import TRANSLATE_PROMPT
from app.schemas import TranslatedParagraph
from app.utils.text import normalize_text

logger = logging.getLogger(__name__)

FIXTURE_FILE = Path(__file__).resolve().parent.parent / "fixtures" / "translations.json"
TRANSLATABLE = {"paragraph", "abstract", "heading", "caption"}

LANGUAGE_NAMES = {
    "zh": "简体中文",
    "en": "English",
    "ja": "日本語",
    "ko": "한국어",
    "th": "ภาษาไทย",
    "yue": "粤语（书面粤文）",
    "it": "Italiano",
}
DEFAULT_TARGET = "zh"

_KANA = re.compile(r"[\u3040-\u30ff]")
_HANGUL = re.compile(r"[\uac00-\ud7af]")
_THAI = re.compile(r"[\u0e00-\u0e7f]")
_CJK = re.compile(r"[\u4e00-\u9fff]")
_ITALIAN_HINTS = re.compile(
    r"\b(che|della|degli|delle|sono|questo|questa|perché|anche|senza|grazie)\b",
    re.IGNORECASE,
)


def detect_language(text: str) -> str:
    """根据字符分布判定原文主语言，返回 LANGUAGE_NAMES 的键。

    以「绝对数量 + 相对占比」双重判定：短句也能识别，长段落不会被单个
    外来词带偏。日文先于中文判断，因为日文同时包含汉字与假名。
    """
    sample = text[:4000]
    if not sample.strip():
        return "en"
    kana = len(_KANA.findall(sample))
    hangul = len(_HANGUL.findall(sample))
    thai = len(_THAI.findall(sample))
    cjk = len(_CJK.findall(sample))
    if kana >= 6 and kana >= cjk * 0.15:
        return "ja"
    if hangul >= 8:
        return "ko"
    if thai >= 6:
        return "th"
    if cjk >= 8:
        return "zh"
    if len(_ITALIAN_HINTS.findall(sample)) >= 2:
        return "it"
    return "en"


def resolve_target(source: str, requested: str) -> str:
    """目标语言与原文相同时自动切到对译语言，保证「互译」总有实际产出。"""
    if requested in LANGUAGE_NAMES and requested != source:
        return requested
    return "en" if source == "zh" else "zh"


def _cache_path(paper_id: str, lang: str) -> Path:
    return settings.papers_root / paper_id / f"translation_{lang}.json"


def _load_cache(paper_id: str, lang: str) -> dict[str, str]:
    path = _cache_path(paper_id, lang)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def _save_cache(paper_id: str, lang: str, cache: dict[str, str]) -> None:
    path = _cache_path(paper_id, lang)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")


def _key(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _load_fixtures() -> dict[str, str]:
    if not FIXTURE_FILE.exists():
        return {}
    try:
        return json.loads(FIXTURE_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


async def translate_pages(
    library,
    paper_id: str,
    page_from: int,
    page_to: int,
    target_lang: str = DEFAULT_TARGET,
) -> tuple[list[TranslatedParagraph], str, str, str]:
    """翻译指定页范围。

    返回 (段落列表, 模式, 实际目标语言, 原文语言)。目标语言与原文一致时会
    自动改为对译语言，前端据此提示「原文已是该语言，已自动切换」。
    """
    record = library.get(paper_id)
    if not record:
        return [], "mock", target_lang, "en"

    blocks: list[dict] = []
    for page in record.parsed.pages:
        if page_from <= page["page"] <= page_to:
            for block in page["blocks"]:
                if block["type"] in TRANSLATABLE and len(block.get("text", "")) >= 8:
                    blocks.append(block)
    if not blocks:
        return [], "mock" if not get_llm().live else "live", target_lang, "en"

    joined = "\n".join(block.get("text", "") for block in blocks)
    source = detect_language(joined)
    target = resolve_target(source, target_lang)
    cache = _load_cache(paper_id, target)
    fixtures = _load_fixtures() if target == "zh" else {}

    llm = get_llm()
    mode = "live" if llm.live else "mock"
    paragraphs: list[TranslatedParagraph] = []
    semaphore = asyncio.Semaphore(4)

    async def translate_one(block: dict) -> TranslatedParagraph:
        src = normalize_text(block["text"])
        key = _key(src)
        cached = cache.get(key)
        if cached:
            return TranslatedParagraph(
                block_id=block["id"],
                page=block["page"],
                bbox=block["bbox"],
                src=src,
                dst=cached,
                cached=True,
            )
        if llm.live:
            async with semaphore:
                try:
                    dst = (
                        await llm.complete(
                            [
                                {"role": "system", "content": "你是学术翻译引擎，只输出译文。"},
                                {
                                    "role": "user",
                                    "content": TRANSLATE_PROMPT.format(
                                        source=LANGUAGE_NAMES[source],
                                        target=LANGUAGE_NAMES[target],
                                        text=src[:2400],
                                    ),
                                },
                            ],
                            temperature=0.1,
                        )
                    ).strip()
                    cache[key] = dst
                except LLMError as exc:
                    logger.warning("翻译失败，使用离线回退: %s", exc)
                    dst = fixtures.get(key) or f"（翻译服务暂不可用）{src}"
        else:
            dst = fixtures.get(key) or (
                f"（离线演示：配置 LLM_API_KEY 后生成{LANGUAGE_NAMES[target]}译文）{src}"
            )
        return TranslatedParagraph(
            block_id=block["id"],
            page=block["page"],
            bbox=block["bbox"],
            src=src,
            dst=dst,
        )

    results = await asyncio.gather(*[translate_one(b) for b in blocks[:120]])
    paragraphs.extend(sorted(results, key=lambda p: (p.page, p.bbox[1], p.bbox[0])))
    if mode == "live":
        _save_cache(paper_id, target, cache)
    return paragraphs, mode, target, source


def find_paragraph_for_block(library, paper_id: str, block_id: str) -> dict | None:
    return library.find_block(paper_id, block_id)
