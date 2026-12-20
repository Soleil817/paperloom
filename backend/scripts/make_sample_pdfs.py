"""生成离线测试用例 PDF（对齐赛题 pdf/ 目录要求）。

产物：
- ``pdf/mutation_guided_tp_v1.pdf``      双栏正文 + 公式 + 表格 + 参考文献
- ``pdf/mutation_guided_tp_v7.pdf``      v1 的「修订版」：新增章节与参考文献（用于语义去重）
- ``pdf/mutation_guided_tp_v1_img.pdf``  仅图像、无文本层（用于扫描件识别路径）

运行：``python scripts/make_sample_pdfs.py``
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
PDF_DIR = ROOT.parent / "pdf"

PAGE_W, PAGE_H = 595, 842
MARGIN = 52
COL_GAP = 18
COL_W = (PAGE_W - 2 * MARGIN - COL_GAP) / 2
BODY_SIZE = 9.2
BOTTOM = PAGE_H - MARGIN

TITLE = "Mutation-Guided Test Prioritization for Evolving Java Projects"
AUTHORS = "Wei Zhang, Lin Chen, and Haoran Liu  -  School of Software, Example University"
ABSTRACT = (
    "Regression test suites in evolving Java projects grow faster than the time budget "
    "available for continuous integration. We present MTP, a mutation-guided test "
    "prioritization approach that ranks test cases by their historical fault-detection "
    "capability measured with mutation score. MTP combines change-impact analysis with a "
    "lightweight learned ranking model, and it runs within the build pipeline without "
    "additional infrastructure. On 12 real-world projects from Defects4J, MTP achieves a "
    "mutation score of 0.81 while executing only 34% of the original test suite, improving "
    "over coverage-based baselines by 17.4% in average percentage of faults detected (APFD)."
)

SECTIONS_V1 = [
    (
        "1 Introduction",
        [
            "Continuous integration (CI) pipelines execute large regression suites for every "
            "commit. In the 12 open-source Java projects we studied, a full suite requires "
            "between 18 and 74 minutes, which delays feedback and increases infrastructure cost.",
            "Test prioritization reorders test cases so that failures are detected earlier. "
            "Existing approaches rely on code coverage [2], historical failure records [5], or "
            "textual similarity between tests and changed code [7]. These signals degrade when "
            "the test suite is refactored or when the change set touches configuration files.",
            "We argue that mutation score is a more faithful proxy for fault-detection capability "
            "than statement coverage, because it rewards tests that actually detect behavioural "
            "changes. Our approach, MTP, ranks tests by a mutation-aware score that is updated "
            "incrementally after each build.",
        ],
    ),
    (
        "2 Related Work",
        [
            "Coverage-based prioritization orders tests by the number of newly covered statements "
            "[2][7]. Rothermel et al. show that total statement coverage is effective for small "
            "programs but scales poorly for long-running suites [2].",
            "Learning-based prioritization trains a ranking model from past test outcomes [5]. "
            "These methods require a long history and are sensitive to flaky tests. Our work "
            "differs by using mutation operators as a cheap, reproducible supervision signal.",
        ],
    ),
    (
        "3 Method",
        [
            "MTP operates in three stages: change-impact analysis, mutation-aware scoring, and "
            "budgeted scheduling. Given a commit, we first compute the set of impacted classes "
            "through static call-graph reachability.",
            "For each impacted class, we generate mutants with the PIT tool and compute the "
            "mutation score of every test case. The ranking score is defined as:",
        ],
    ),
    (
        "EQUATION",
        [
            "score(t) = alpha * MS(t, C) + beta * Fail(t) + gamma * Cost(t)^(-1)",
        ],
    ),
    (
        "3.1 Budgeted Scheduling",
        [
            "where MS(t, C) is the mutation score of test t on impacted classes C, Fail(t) is the "
            "historical failure frequency, and Cost(t) is the average execution time. We set "
            "alpha = 0.55, beta = 0.30 and gamma = 0.15, tuned on a held-out project.",
            "The scheduler selects tests greedily until the time budget is exhausted, then "
            "appends the remaining suite in original order to preserve completeness.",
        ],
    ),
    (
        "4 Experiments",
        [
            "We evaluate MTP on 12 projects from Defects4J. Table 1 reports the mutation score and "
            "APFD at a 40% execution budget.",
        ],
    ),
    ("TABLE", []),
    (
        "4.1 Results",
        [
            "MTP reports a mutation score of 0.81 on Defects4J at a 34% budget, while the "
            "coverage-based baseline reaches 0.69 and random ordering reaches 0.52. The "
            "improvement in APFD is 17.4% on average and 23.1% on the largest project.",
            "Ablation shows that removing the cost term decreases APFD by 6.2%, confirming that "
            "execution time must be modelled explicitly.",
        ],
    ),
    (
        "5 Threats to Validity",
        [
            "Our evaluation covers Java projects only; generalization to Python and JavaScript "
            "requires different mutation operators. Mutation generation adds 11% wall-clock "
            "overhead to the build, which we consider acceptable for nightly builds.",
        ],
    ),
    (
        "6 Conclusion",
        [
            "MTP ranks regression tests by mutation-aware scores and executes one third of the "
            "suite while detecting most faults earlier. The approach integrates into existing CI "
            "pipelines without extra infrastructure.",
        ],
    ),
]

FUTURE_SECTION = (
    "7 Future Work",
    [
        "We plan to extend MTP to Python projects using mutmut and to evaluate cross-language "
        "transfer of the ranking model. Another direction is to predict mutation score from "
        "static embeddings, avoiding mutant generation entirely. We also leave the study of "
        "flaky-test-aware scheduling to future work.",
    ],
)

REFERENCES_V1 = [
    "[1] W. Zhang, L. Chen. Mutation-Guided Test Prioritization. In Proc. ICSE, 2023.",
    "[2] G. Rothermel, R. Untch, C. Chu, M. Harrold. Prioritizing Test Cases for Regression Testing. IEEE TSE, 2001.",
    "[3] R. Just, D. Jalali, M. Ernst. Defects4J: A Database of Existing Faults. In Proc. ISSTA, 2014.",
    "[4] H. Coles, T. Laurent, C. Henard. PIT: A Practical Mutation Testing Tool for Java. In Proc. ISSTA, 2016.",
    "[5] S. Yoo, M. Harman. Regression Testing Minimization, Selection and Prioritization: A Survey. STVR, 2012.",
    "[6] M. Papadakis, M. Kintis, J. Zhang. Mutation Testing Advances: An Analysis and Survey. Advances in Computers, 2019.",
    "[7] D. Hao, L. Zhang, L. Zhang. A Unified Test Case Prioritization Approach. ACM TOSEM, 2014.",
    "[8] J. Zhang, Y. Lou, L. Zhang. Is Mutation Testing Ready for Industrial Adoption? In Proc. ICST, 2022.",
]

REFERENCES_V7 = REFERENCES_V1 + [
    "[9] A. Shi, T. Zhang, P. Liang. Understanding Flaky Tests in Continuous Integration. In Proc. FSE, 2021.",
    "[10] Y. Lou, J. Chen, L. Zhang. Deep Learning Based Test Prioritization Revisited. In Proc. ASE, 2023.",
    "[11] K. Liu, X. Wang. Benchmarking Mutation Testing for Python. arXiv:2401.01234, 2024.",
]

TABLE_ROWS = [
    ["Proj", "Tests", "Budget", "MS", "APFD"],
    ["Lang", "1120", "34%", "0.83", "0.78"],
    ["Chart", "2205", "36%", "0.79", "0.74"],
    ["Closure", "7920", "31%", "0.81", "0.80"],
    ["Math", "4021", "35%", "0.82", "0.77"],
]


class FlowWriter:
    """两栏排版写入器：自动换行、自动换栏、自动换页。"""

    def __init__(self, doc: pymupdf.Document) -> None:
        self.doc = doc
        self.page = None
        self.col = 0
        self.y = MARGIN
        self.page_top = MARGIN  # 首页标题块之下的栏顶
        self._new_page(first=True)

    def _new_page(self, first: bool = False) -> None:
        self.page = self.doc.new_page(width=PAGE_W, height=PAGE_H)
        self.col = 0
        self.y = MARGIN
        self.page_top = MARGIN
        if first:
            self.y = self._write_title_block()
            self.page_top = self.y

    def _rect(self) -> pymupdf.Rect:
        x0 = MARGIN + self.col * (COL_W + COL_GAP)
        return pymupdf.Rect(x0, self.y, x0 + COL_W, BOTTOM)

    def _ensure(self, height: float) -> None:
        if self.y + height <= BOTTOM:
            return
        if self.col == 0:
            self.col = 1
            self.y = self.page_top
        else:
            self._new_page()

    def _write_title_block(self) -> float:
        title_rect = pymupdf.Rect(MARGIN, MARGIN, PAGE_W - MARGIN, MARGIN + 70)
        self.page.insert_textbox(title_rect, TITLE, fontsize=17, fontname="tibo", align=1, lineheight=1.25)
        author_rect = pymupdf.Rect(MARGIN, MARGIN + 74, PAGE_W - MARGIN, MARGIN + 96)
        self.page.insert_textbox(author_rect, AUTHORS, fontsize=9, fontname="tiro", align=1)
        y = MARGIN + 104
        self.page.insert_text((MARGIN, y), "Abstract", fontsize=10.5, fontname="tibo")
        y += 14
        used = self.page.insert_textbox(
            pymupdf.Rect(MARGIN, y, PAGE_W - MARGIN, y + 120),
            ABSTRACT,
            fontsize=BODY_SIZE,
            fontname="tiro",
            align=3,
            lineheight=1.32,
        )
        abstract_height = 120 - max(used, 0)
        return y + abstract_height + 18

    def heading(self, text: str, size: float = 11.0) -> None:
        if self.y > BOTTOM - 40:
            if self.col == 0:
                self.col, self.y = 1, self.page_top
            else:
                self._new_page()
        self.page.insert_text((self._rect().x0, self.y + size), text, fontsize=size, fontname="tibo")
        self.y += size + 8

    def para(self, text: str, fontname: str = "tiro") -> None:
        chars_per_line = max(20, int(COL_W / (BODY_SIZE * 0.48)))
        lines = max(1, math.ceil(len(text) / chars_per_line))
        height = lines * BODY_SIZE * 1.34 + 6
        self._ensure(height)
        rect = self._rect()
        remaining = self.page.insert_textbox(
            pymupdf.Rect(rect.x0, self.y + 3, rect.x1, rect.y1),
            text,
            fontsize=BODY_SIZE,
            fontname=fontname,
            align=3,
            lineheight=1.34,
        )
        self.y += max(0, rect.y1 - (self.y + 3) - remaining) + 6

    def table(self, rows: list[list[str]]) -> None:
        row_h = 14
        height = row_h * len(rows) + 12
        self._ensure(height)
        rect = self._rect()
        x0, x1 = rect.x0, rect.x1
        top = self.y + 20
        caption = "Table 1: Mutation score and APFD at a 40% execution budget."
        self.page.insert_text((x0, self.y + 12), caption, fontsize=8, fontname="tibo")
        col_w = (x1 - x0) / len(rows[0])
        for r, row in enumerate(rows):
            y0 = top + r * row_h
            y1 = y0 + row_h
            self.page.draw_rect(pymupdf.Rect(x0, y0, x1, y1), color=(0, 0, 0), width=0.6)
            for c in range(len(rows[0]) + 1):
                x = x0 + c * col_w
                self.page.draw_line((x, y0), (x, y1), color=(0, 0, 0), width=0.6)
            for c, cell in enumerate(row):
                self.page.insert_text(
                    (x0 + c * col_w + 3, y0 + 10),
                    cell,
                    fontsize=7.2,
                    fontname="tibo" if r == 0 else "tiro",
                )
        self.y = top + len(rows) * row_h + 10

    def equation(self, text: str) -> None:
        self._ensure(26)
        rect = self._rect()
        self.page.insert_text((rect.x0 + 18, self.y + 14), text, fontsize=10, fontname="tiit")
        self.y += 26


def build_paper(path: Path, sections: list[tuple[str, list[str]]], references: list[str]) -> None:
    doc = pymupdf.open()
    writer = FlowWriter(doc)
    for title, paragraphs in sections:
        if title == "EQUATION":
            for line in paragraphs:
                writer.equation(line)
            continue
        if title == "TABLE":
            writer.table(TABLE_ROWS)
            continue
        writer.heading(title)
        for text in paragraphs:
            writer.para(text)

    writer.heading("References", size=10.5)
    for ref in references:
        writer.para(ref, fontname="tiro")
    doc.save(path)
    doc.close()


def build_scanned(v1_path: Path, out_path: Path) -> None:
    """把文字版逐页渲染成图片再组装，模拟扫描件（无文本层）。"""
    src = pymupdf.open(v1_path)
    out = pymupdf.open()
    for page in src:
        pix = page.get_pixmap(dpi=150, colorspace=pymupdf.csGRAY)
        new_page = out.new_page(width=page.rect.width, height=page.rect.height)
        new_page.insert_image(new_page.rect, pixmap=pix)
    out.save(out_path)
    out.close()
    src.close()


def main() -> int:
    PDF_DIR.mkdir(parents=True, exist_ok=True)
    v1 = PDF_DIR / "mutation_guided_tp_v1.pdf"
    v7 = PDF_DIR / "mutation_guided_tp_v7.pdf"
    scanned = PDF_DIR / "mutation_guided_tp_v1_img.pdf"

    build_paper(v1, SECTIONS_V1, REFERENCES_V1)
    v7_sections = list(SECTIONS_V1)
    insert_at = next(i for i, (t, _) in enumerate(v7_sections) if t.startswith("6 Conclusion"))
    v7_sections.insert(insert_at, FUTURE_SECTION)
    build_paper(v7, v7_sections, REFERENCES_V7)
    build_scanned(v1, scanned)

    for path in (v1, v7, scanned):
        print(f"generated {path.name}  {path.stat().st_size / 1024:.1f} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
