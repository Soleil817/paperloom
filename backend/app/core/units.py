"""用大模型复核「语义单元」边界，作为规则解析的兜底。

规则解析覆盖了图表、伪代码、文献条目等常见版式；遇到奇怪排版时，把同一页的块清单
交给模型判断「哪些相邻块属于同一体」，写回 meta.group_bbox。结果随 parsed.json 缓存，
重复阅读不再调用模型。
"""

from __future__ import annotations

import asyncio
import logging
import os

from app.core.llm import get_llm, parse_json_loose
from app.core.parser import ParsedDoc

logger = logging.getLogger(__name__)

MAX_BLOCKS = 60
MAX_PAGES = 40
CONCURRENCY = 4
SNIPPET = 56

SYSTEM_PROMPT = (
    "你是学术 PDF 版面分析助手。输入是同一页的文本块列表，每行格式："
    "序号|类型|y坐标|首字内容。请判断哪些相邻块在语义上属于同一个整体单元、应一起框选。"
    "规则：1) 绝对不能把一句完整的话切成两半；"
    "2) 定义/定理/引理/命题/例子/算法标题与其正文属于同一单元；图表与其题注属于同一单元；"
    "3) 参考文献每条 [N] 独立成组，绝不与相邻条目合并；"
    "4) 普通正文段落各自成组，不要跨段合并；"
    "5) 只合并序号相邻、y 坐标接近的块；"
    "6) 类型为 footer 的页脚块永远单独成组，不得与其他块合并；"
    "7) 分处左右两栏的块绝对不能合并成一组。"
    '输出 JSON：{"groups": [[序号, 序号], ...]}，只列出成员数大于 1 的组；没有则返回 {"groups": []}。'
)


def _enabled() -> bool:
    return os.getenv("PAPERLOOM_LLM_UNITS", "1").strip().lower() not in ("0", "false", "off")


def _listing(blocks: list[dict]) -> str:
    lines = []
    for index, block in enumerate(blocks):
        text = (block.get("text") or "").replace("\n", " ")[:SNIPPET]
        lines.append(f"{index}|{block['type']}|{round(float(block['bbox'][1]))}|{text}")
    return "\n".join(lines)


async def _refine_page(page: dict) -> int:
    blocks = page.get("blocks") or []
    if not (2 <= len(blocks) <= MAX_BLOCKS):
        return 0
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": _listing(blocks)},
    ]
    try:
        raw = await get_llm().complete(messages, temperature=0, json_mode=True)
        data = parse_json_loose(raw)
    except Exception as exc:  # noqa: BLE001 - 复核失败必须回落到规则结果
        logger.warning("语义单元复核失败 page=%s: %s", page.get("page"), exc)
        return 0
    groups = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(groups, list):
        return 0
    applied = 0
    for group in groups:
        if not isinstance(group, list):
            continue
        indexes = sorted({int(i) for i in group if str(i).isdigit() or isinstance(i, int)})
        indexes = [i for i in indexes if 0 <= i < len(blocks)]
        # 只接受序号相邻的合并，避免模型把相隔很远的块硬拼在一起
        if len(indexes) < 2 or indexes[-1] - indexes[0] > len(indexes) + 1:
            continue
        members = [blocks[i] for i in indexes]
        if any(member.get("type") == "footer" for member in members):
            continue  # 页脚保持独立，避免把正文命中区扩到版权行
        # 分处左右两栏的块不能合成一组，否则浮窗会截出横跨两栏的杂乱长条
        mid = float(page.get("width") or 612) / 2
        left_side = [m for m in members if m["bbox"][2] <= mid + 8]
        right_side = [m for m in members if m["bbox"][0] >= mid - 8]
        if left_side and right_side:
            continue
        # 组框只能扩大不能缩小：并上成员自身 bbox 与规则阶段已有的 group_bbox
        boxes = [m["bbox"] for m in members] + [m["meta"]["group_bbox"] for m in members if "group_bbox" in m.get("meta", {})]
        box = [
            round(min(b[0] for b in boxes), 2),
            round(min(b[1] for b in boxes), 2),
            round(max(b[2] for b in boxes), 2),
            round(max(b[3] for b in boxes), 2),
        ]
        for member in members:
            member.setdefault("meta", {})["group_bbox"] = box
        applied += 1
    return applied


async def refine_block_units(parsed: ParsedDoc) -> int:
    """并行复核各页单元边界，返回应用到的分组数；失败时静默回落到规则结果。"""
    if not _enabled():
        return 0
    pages = parsed.pages[:MAX_PAGES]
    semaphore = asyncio.Semaphore(CONCURRENCY)

    async def run(page: dict) -> int:
        async with semaphore:
            return await _refine_page(page)

    try:
        results = await asyncio.gather(*(run(page) for page in pages))
    except Exception as exc:  # noqa: BLE001
        logger.warning("语义单元复核中断: %s", exc)
        return 0
    return sum(results)
