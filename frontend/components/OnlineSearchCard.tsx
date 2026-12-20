"use client";

import { useState } from "react";

import { describeError, importOnline, searchOnline, type OnlinePaper, type PaperMeta } from "@/lib/api";

interface Props {
  onImported: (paper: PaperMeta) => void;
}

/** arXiv 在线检索卡片：检索 → 预览题录 → 一键下载全文入库。 */
export default function OnlineSearchCard({ onImported }: Props) {
  const [query, setQuery] = useState("mutation testing");
  const [results, setResults] = useState<OnlinePaper[]>([]);
  const [searching, setSearching] = useState(false);
  const [importing, setImporting] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const runSearch = async () => {
    const keyword = query.trim();
    if (keyword.length < 2) return;
    setSearching(true);
    setError(null);
    setNotice(null);
    try {
      setResults(await searchOnline(keyword, 8));
    } catch (err) {
      setError(describeError(err));
    } finally {
      setSearching(false);
    }
  };

  const handleImport = async (item: OnlinePaper) => {
    setImporting(item.arxiv_id);
    setError(null);
    setNotice(null);
    try {
      const paper = await importOnline(item.arxiv_id);
      onImported(paper);
      setNotice(`已导入《${paper.title || item.arxiv_id}》，可直接检索问答`);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setImporting(null);
    }
  };

  return (
    <div className="space-y-2">
      <div className="flex gap-1.5">
        <input
          className="field h-8 flex-1"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") void runSearch();
          }}
          placeholder="arXiv 检索，如 mutation testing"
          aria-label="arXiv 检索词"
        />
        <button
          type="button"
          className="btn h-8 shrink-0 px-3"
          onClick={() => void runSearch()}
          disabled={searching || query.trim().length < 2}
        >
          {searching ? "检索中…" : "检索"}
        </button>
      </div>

      {error ? <p className="text-[11px] leading-relaxed text-err">{error}</p> : null}
      {notice ? <p className="text-[11px] leading-relaxed text-accent">{notice}</p> : null}

      {results.length > 0 ? (
        <ul className="max-h-[340px] space-y-1.5 overflow-y-auto pr-1">
          {results.map((item) => (
            <li key={item.arxiv_id} className="rounded border border-rule bg-raised px-2 py-1.5">
              <p className="line-clamp-2 text-[11.5px] leading-snug text-ink">{item.title}</p>
              <div className="mt-1 flex items-center justify-between gap-2">
                <span className="truncate text-[10px] text-ink-faint">
                  {item.year ?? "—"} · {item.authors.slice(0, 3).join(", ")}
                  {item.authors.length > 3 ? " 等" : ""}
                </span>
                <button
                  type="button"
                  className="btn btn-primary h-6 shrink-0 px-2 text-[11px]"
                  onClick={() => void handleImport(item)}
                  disabled={importing !== null}
                >
                  {importing === item.arxiv_id ? "导入中…" : "导入"}
                </button>
              </div>
            </li>
          ))}
        </ul>
      ) : null}

      {!searching && results.length === 0 && !error ? (
        <p className="text-[10.5px] leading-relaxed text-ink-faint">
          走 arXiv 官方接口，无需 Key；导入后自动解析、分块、建索引，与本地 PDF 同一链路。
        </p>
      ) : null}
    </div>
  );
}
