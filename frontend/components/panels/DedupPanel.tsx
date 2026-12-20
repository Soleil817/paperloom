"use client";

import { useCallback, useEffect, useState } from "react";
import { dedupPapers, describeError, type DedupResponse } from "@/lib/api";
import { percent } from "@/lib/format";
import { Chip, EmptyState, ErrorNotice, SectionLabel, Spinner } from "../ui";

/** 版本去重：主版本 / 副本 + 相似度 + 差异条目。 */
export default function DedupPanel({ paperIds }: { paperIds: string[] }) {
  const [data, setData] = useState<DedupResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const key = paperIds.join(",");

  const load = useCallback(async () => {
    if (!key) {
      setData({ groups: [], scanned: 0 });
      return;
    }
    setLoading(true);
    try {
      const result = await dedupPapers(key.split(","));
      setData(result);
      setError(null);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setLoading(false);
    }
  }, [key]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="space-y-3 p-3">
      <SectionLabel extra={`扫描 ${data?.scanned ?? 0} 篇`}>版本去重</SectionLabel>

      {loading && !data ? <Spinner label="比对标题与摘要向量" /> : null}
      {error ? <ErrorNotice compact message={error} onRetry={() => void load()} /> : null}

      {data && !loading && data.groups.length === 0 ? (
        <EmptyState
          compact
          title="未发现同源版本"
          hint="判定条件：标题归一化相似度 ≥ 0.9，或摘要向量相似度 ≥ 0.93，或 arXiv 主版本号相同。"
        />
      ) : null}

      {data?.groups.map((group, groupIndex) => (
        <div key={`${group.canonical.paper_id}-${groupIndex}`} className="card overflow-hidden">
          <div className="border-b border-rule bg-sunken px-2.5 py-2">
            <div className="flex items-center justify-between gap-2">
              <span className="label-caps">主版本</span>
              <Chip tone="ok">保留</Chip>
            </div>
            <p className="mt-1 font-serif text-[12.5px] leading-snug text-ink">{group.canonical.title}</p>
            <p className="mt-1 font-mono text-[10px] text-ink-faint">
              pp. 1–{group.canonical.page_count}
              {group.canonical.year ? ` · ${group.canonical.year}` : ""}
              {group.canonical.arxiv_id ? ` · ${group.canonical.arxiv_id}` : ""}
            </p>
          </div>

          {group.duplicates.map((dup) => (
            <div key={dup.paper_id} className="border-t border-rule px-2.5 py-2 first:border-t-0">
              <div className="flex items-start justify-between gap-2">
                <p className="min-w-0 flex-1 text-[12px] leading-snug text-ink">{dup.title}</p>
                <span className="shrink-0 font-mono text-[10.5px] text-warn">
                  {percent(dup.similarity, 1)}
                </span>
              </div>
              <p className="mt-0.5 font-mono text-[10px] text-ink-faint">
                pp. 1–{dup.page_count}
                {dup.year ? ` · ${dup.year}` : ""}
                {dup.arxiv_id ? ` · ${dup.arxiv_id}` : ""}
              </p>
              <ul className="mt-1.5 space-y-0.5">
                {dup.diff_summary.map((line) => (
                  <li key={line} className="flex gap-1.5 text-[11px] leading-relaxed text-ink-muted">
                    <span className="text-ink-faint">·</span>
                    <span>{line}</span>
                  </li>
                ))}
              </ul>
            </div>
          ))}

          <p className="border-t border-rule bg-sunken px-2.5 py-1.5 text-[10.5px] leading-relaxed text-ink-faint">
            {group.reason}
          </p>
        </div>
      ))}
    </div>
  );
}
