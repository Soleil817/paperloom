"use client";

import Link from "next/link";
import { useState } from "react";
import type { PaperMeta } from "@/lib/api";
import { formatBytes, formatDate, truncate } from "@/lib/format";
import { Chip, MetaRow, StatusDot } from "./ui";

/** 论文卡片：以期刊目录的行式排版承载高密度元信息。 */
export default function PaperCard({
  paper,
  index,
  onDelete,
  deleting,
}: {
  paper: PaperMeta;
  index: number;
  onDelete: (paperId: string) => void;
  deleting: boolean;
}) {
  const [confirming, setConfirming] = useState(false);
  const authors = paper.authors.length > 0 ? paper.authors.join(" · ") : "作者信息未识别";

  return (
    <article className="group relative -mx-3 grid grid-cols-[34px_minmax(0,1fr)_auto] items-start gap-3 rounded-sm border-b border-rule px-3 py-[18px] transition-colors hover:bg-accent-wash">
      <span className="pt-1 font-mono text-[10.5px] text-ink-faint transition-colors group-hover:text-accent">
        {`${index + 1}`.padStart(2, "0")}
      </span>

      <div className="min-w-0">
        <Link href={`/reader/${paper.paper_id}`} className="block">
          <h3 className="font-serif text-[15px] leading-snug text-ink decoration-rule-strong underline-offset-4 group-hover:underline">
            {paper.title || "（未识别标题）"}
          </h3>
          <p className="mt-1 truncate text-[11.5px] text-ink-muted">{truncate(authors, 96)}</p>
          <MetaRow
            items={[
              paper.year ? `${paper.year}` : "年份未知",
              `pp. 1–${paper.page_count}`,
              `${paper.chunk_count} chunks`,
              `${paper.reference_count} refs`,
              formatBytes(paper.size_bytes),
              paper.arxiv_id ?? false,
              formatDate(paper.created_at),
            ]}
          />
        </Link>

        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          {paper.two_column ? <Chip title="版面解析判定为双栏">双栏</Chip> : null}
          {paper.scanned ? (
            <Chip tone="warn" title="原始 PDF 未检测到可抽取文本层">
              <StatusDot tone="warn" /> 扫描件
            </Chip>
          ) : (
            <Chip tone="ok" title="具备可抽取文本层">
              <StatusDot tone="ok" /> 文本层
            </Chip>
          )}
          {paper.ocr ? (
            <Chip tone="ok" title="已通过 Tesseract OCR 补齐文本层，可检索、可翻译">
              OCR
            </Chip>
          ) : null}
          {paper.outline.length > 0 ? <Chip title="标题树节点数">{paper.outline.length} 章节</Chip> : null}
          {paper.warnings.length > 0 ? (
            <Chip
              tone="warn"
              title={paper.warnings.join("\n")}
              className="max-w-[320px] truncate"
            >
              警告 {paper.warnings.length} 条
            </Chip>
          ) : null}
        </div>

        {paper.warnings.length > 0 ? (
          <p className="mt-1.5 text-[11px] leading-relaxed text-warn">
            {truncate(paper.warnings[0], 140)}
          </p>
        ) : null}
      </div>

      <div className="flex flex-col items-end gap-1.5">
        <Link
          href={`/reader/${paper.paper_id}`}
          className="font-mono text-[10.5px] text-ink-faint transition-colors hover:text-accent"
        >
          阅读 →
        </Link>
        {confirming ? (
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              className="btn border-err text-err hover:border-err hover:bg-sunken"
              disabled={deleting}
              onClick={() => onDelete(paper.paper_id)}
            >
              {deleting ? "删除中" : "确认删除"}
            </button>
            <button type="button" className="btn btn-quiet" onClick={() => setConfirming(false)}>
              取消
            </button>
          </div>
        ) : (
          <button
            type="button"
            className="btn btn-quiet opacity-0 transition-opacity focus-visible:opacity-100 group-hover:opacity-100"
            onClick={() => setConfirming(true)}
            title="从资料库移除该论文（不会删除原始 PDF 文件）"
          >
            删除
          </button>
        )}
      </div>
    </article>
  );
}
