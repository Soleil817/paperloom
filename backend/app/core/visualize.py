"""表格 → Mermaid / TikZ 转换。

赛题测试项包含「CSV 图表转化为 TikZ/Mermaid」，这里给出确定性转换：
- 数值型表格 → Mermaid ``xychart-beta`` 柱状图 / TikZ ``pgfplots`` 柱状图；
- 非数值型表格 → Mermaid 流程图（对比关系）或 TikZ 表格节点。
"""

from __future__ import annotations

import csv
import io
import re

_NUM_RE = re.compile(r"^-?\d+(?:\.\d+)?%?$")
_TEX_ESCAPE = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


def parse_table(block: dict) -> list[list[str]]:
    """从解析结果中恢复二维表格（优先使用 CSV，其次 Markdown）。"""
    meta = block.get("meta") or {}
    rows = meta.get("rows")
    if rows:
        return [[str(c) for c in row] for row in rows]
    csv_text = meta.get("csv")
    if csv_text:
        return [row for row in csv.reader(io.StringIO(csv_text)) if row]
    return _parse_markdown_table(block.get("text", ""))


def _parse_markdown_table(text: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if all(set(c) <= {"-", ":"} for c in cells):
            continue
        rows.append(cells)
    return rows


def _to_number(cell: str) -> float | None:
    cell = cell.strip().replace(",", "")
    if _NUM_RE.match(cell):
        return float(cell.rstrip("%"))
    return None


def analyze_table(rows: list[list[str]]) -> dict:
    """判定类别列/数值列，返回绘图所需的统一中间结构。"""
    if not rows or len(rows) < 2:
        return {"numeric": False, "categories": [], "series": [], "header": [], "rows": rows}
    header = rows[0]
    body = rows[1:]
    numeric_cols: list[int] = []
    for col in range(len(header)):
        values = [row[col] for row in body if col < len(row)]
        if not values:
            continue
        numeric = sum(1 for v in values if _to_number(v) is not None)
        if numeric / len(values) >= 0.6:
            numeric_cols.append(col)
    label_col = next((i for i in range(len(header)) if i not in numeric_cols), 0)
    categories = [row[label_col] if label_col < len(row) else f"行{i + 1}" for i, row in enumerate(body)]
    series = []
    for col in numeric_cols:
        series.append(
            {
                "name": header[col] or f"系列{len(series) + 1}",
                "values": [(_to_number(row[col]) if col < len(row) else None) or 0.0 for row in body],
            }
        )
    return {
        "numeric": bool(series),
        "header": header,
        "categories": categories,
        "series": series,
        "label_col": label_col,
        "numeric_cols": numeric_cols,
        "rows": rows,
    }


def to_mermaid(rows: list[list[str]], title: str = "表格数据") -> str:
    info = analyze_table(rows)
    if info["numeric"] and info["series"]:
        series = info["series"][0]
        categories = ", ".join(f'"{c}"' for c in info["categories"][:30])
        values = ", ".join(f"{v:g}" for v in series["values"][:30])
        max_v = max(series["values"] or [1.0]) or 1.0
        lines = [
            "xychart-beta",
            f'    title "{_mermaid_escape(title)}"',
            f"    x-axis [{categories}]",
            f'    y-axis "{_mermaid_escape(series["name"])}" 0 --> {max_v * 1.15:.4g}',
            f"    bar [{values}]",
        ]
        return "\n".join(lines)

    # 非数值表格：用流程图表达行级对应关系
    lines = ["flowchart TD"]
    for r, row in enumerate(info["rows"][:20]):
        node_id = f"R{r}"
        label = " / ".join(cell for cell in row if cell)[:120]
        lines.append(f'    {node_id}["{_mermaid_escape(label)}"]')
        if r > 0:
            lines.append(f"    R{r - 1} --> {node_id}")
    return "\n".join(lines)


def to_tikz(rows: list[list[str]], title: str = "Table Data") -> str:
    info = analyze_table(rows)
    if info["numeric"] and info["series"]:
        series = info["series"][0]
        coords = " ".join(
            f"({_tex(_short(c))},{v:g})" for c, v in zip(info["categories"], series["values"], strict=False)
        )
        max_v = max(series["values"] or [1.0]) or 1.0
        return "\n".join(
            [
                r"\begin{tikzpicture}",
                r"\begin{axis}[",
                r"    ybar,",
                f"    ylabel={{{_tex(series['name'])}}},",
                "    symbolic x coords={" + ",".join(_tex(_short(c)) for c in info["categories"]) + "},",
                "    xtick=data,",
                "    x tick label style={rotate=25,anchor=east,font=\\small},",
                f"    ymin=0, ymax={max_v * 1.2:g},",
                r"    width=\linewidth, height=6cm,",
                r"    nodes near coords, every node near coord/.append style={font=\scriptsize},",
                r"]",
                f"\\addplot coordinates {{{coords}}};",
                r"\end{axis}",
                r"\end{tikzpicture}",
                f"% source: {_tex(title)}",
            ]
        )
    # 非数值：TikZ 矩阵表
    header = info["header"] or []
    body = info["rows"][1:9] if len(info["rows"]) > 1 else info["rows"]
    colspec = "|" + "l|" * max(1, len(header))
    lines = [r"\begin{tabular}{" + colspec + "}", r"\hline"]
    if header:
        lines.append(" & ".join(_tex(c) for c in header) + r" \\" + r" \hline")
    for row in body:
        lines.append(" & ".join(_tex(c) for c in row) + r" \\" + r" \hline")
    lines.append(r"\end{tabular}")
    return "\n".join(lines)


def _short(value: str, limit: int = 18) -> str:
    value = value.strip() or "?"
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _tex(value: str) -> str:
    out = "".join(_TEX_ESCAPE.get(ch, ch) for ch in str(value))
    return out.replace("…", "...")


def _mermaid_escape(value: str) -> str:
    return str(value).replace('"', "'").replace("\n", " ")[:160]
