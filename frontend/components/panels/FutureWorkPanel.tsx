"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { describeError, futureWork, type FutureWorkResponse } from "@/lib/api";
import { truncate } from "@/lib/format";
import { Chip, EmptyState, ErrorNotice, SectionLabel, Spinner } from "../ui";

/** Future Work：按语义簇分组，每条都带原始出处页码，可直接跳转核对。 */
export default function FutureWorkPanel({
  paperIds,
  onJump,
}: {
  paperIds: string[];
  onJump: (paperId: string, page: number) => void;
}) {
  const [data, setData] = useState<FutureWorkResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const key = paperIds.join(",");

  const load = useCallback(async () => {
    if (!key) {
      setData({ items: [], clusters: {} });
      return;
    }
    setLoading(true);
    try {
      const result = await futureWork(key.split(","));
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

  const grouped = useMemo(() => {
    const map = new Map<string, FutureWorkResponse["items"]>();
    for (const item of data?.items ?? []) {
      const clusterKey = item.cluster || "未聚类";
      const list = map.get(clusterKey) ?? [];
      list.push(item);
      map.set(clusterKey, list);
    }
    return Array.from(map.entries());
  }, [data]);

  return (
    <div className="space-y-3 p-3">
      <SectionLabel extra={`${data?.items.length ?? 0} 条 / ${grouped.length} 簇`}>未来工作</SectionLabel>

      {loading && !data ? <Spinner label="抽取并聚类 Future Work" /> : null}
      {error ? <ErrorNotice compact message={error} onRetry={() => void load()} /> : null}

      {data && !loading && data.items.length === 0 ? (
        <EmptyState
          compact
          title="未抽取到 Future Work 陈述"
          hint="后端依据 future work / limitation / open question 等语言学线索在结论与讨论章节内抽取。"
        />
      ) : null}

      {grouped.map(([clusterKey, items], groupIndex) => (
        <section key={clusterKey} className="card overflow-hidden">
          <header className="flex items-center justify-between gap-2 border-b border-rule bg-sunken px-2.5 py-1.5">
            <span className="label-caps">研究方向 {`${groupIndex + 1}`.padStart(2, "0")}</span>
            <Chip>{items.length} 条</Chip>
          </header>
          <ul>
            {items.map((item, index) => (
              <li
                key={`${item.paper_id}-${item.page}-${index}`}
                className="border-t border-rule px-2.5 py-2 first:border-t-0"
              >
                <p className="text-[12px] leading-relaxed text-ink">{item.text}</p>
                <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1">
                  <button
                    type="button"
                    onClick={() => onJump(item.paper_id, item.page)}
                    className="link-quiet max-w-full truncate font-mono text-[10px]"
                    title={`跳转到《${item.paper_title}》第 ${item.page} 页`}
                  >
                    {truncate(item.paper_title, 34)} · p.{item.page}
                  </button>
                  {item.merged_from.length > 0 ? (
                    <Chip title="同簇合并的重复表述数量">合并 {item.merged_from.length}</Chip>
                  ) : null}
                </div>
                <details className="mt-1.5">
                  <summary className="cursor-pointer select-none font-mono text-[10px] text-ink-faint hover:text-ink-muted">
                    原文引证
                  </summary>
                  <p className="mt-1 border-l border-rule-strong pl-2 text-[11px] leading-relaxed text-ink-muted">
                    {truncate(item.quote, 320)}
                  </p>
                </details>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
