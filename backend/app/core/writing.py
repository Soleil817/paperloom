"""汉译英学术写作：一次 LLM 调用生成多风格英文版本，便于论文写作对照。"""

from __future__ import annotations

from app.core.llm import LLMError, get_llm
from app.core.prompts import WRITING_PROMPT
from app.schemas import WritingResponse, WritingStyle, WritingVersion

STYLE_LABELS: dict[str, str] = {
    "academic": "学术化",
    "literal": "直译",
    "concise": "简洁",
}
DEFAULT_STYLES: list[WritingStyle] = ["academic", "literal", "concise"]


def _fallback_version(style: WritingStyle, text: str) -> WritingVersion:
    label = STYLE_LABELS.get(style, style)
    return WritingVersion(
        style=style,
        label=label,
        text=f"[{label} 占位] 模型未返回该风格结果。原文：{text}",
    )


async def translate_writing(
    text: str,
    styles: list[WritingStyle] | None = None,
    terminology: list[dict] | None = None,
    field: str | None = None,
) -> WritingResponse:
    text = (text or "").strip()
    styles = styles or list(DEFAULT_STYLES)
    terminology = terminology or []

    if not text:
        return WritingResponse(mode="mock")

    llm = get_llm()
    mode = "live" if llm.live else "mock"

    term_block = (
        "\n".join(f"- {t.get('zh', '')} → {t.get('en', '')}" for t in terminology if t.get("zh"))
        or "（无）"
    )
    prompt = WRITING_PROMPT.format(
        terminology=term_block,
        field=field or "（未指定）",
        text=text,
    )

    try:
        data = await llm.complete_json(
            [
                {"role": "system", "content": "你是英文学术写作助手，只输出合法 JSON。"},
                {"role": "user", "content": prompt},
            ]
        )
    except (LLMError, ValueError, TypeError) as exc:
        return WritingResponse(
            versions=[_fallback_version(s, text) for s in styles],
            notes=f"LLM 不可用，返回占位结果：{exc}",
            mode="mock",
        )

    raw_versions = data.get("versions") or []
    versions: list[WritingVersion] = []
    seen: set[str] = set()
    for item in raw_versions:
        if not isinstance(item, dict):
            continue
        style = item.get("style")
        out = (item.get("text") or "").strip()
        if style not in STYLE_LABELS or not out or style in seen:
            continue
        seen.add(style)
        versions.append(
            WritingVersion(style=style, label=item.get("label") or STYLE_LABELS[style], text=out)
        )
    # 补齐用户选择但模型漏返回的风格，保证每档都有结果可对照
    for s in styles:
        if s not in seen:
            versions.append(_fallback_version(s, text))

    return WritingResponse(versions=versions, notes=str(data.get("notes") or ""), mode=mode)
