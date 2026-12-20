"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  describeError,
  getReferences,
  type CitationMention,
  type ReferenceEntry,
} from "@/lib/api";
import { truncate } from "@/lib/format";
import { Chip, EmptyState, ErrorNotice, Spinner } from "../ui";

export interface ReferenceJump {
  page: number;
  bbox?: number[];
}

/** 引文面板：正文引用 ↔ 参考文献双向定位，点击即可在原页高亮。 */
export default function ReferencePanel({
  paperId,
  focus,
  onJump,
}: {
  paperId: string;
  /** 由正文 [12] 触发的定位请求；nonce 变化即重新定位 */
  focus?: { key: string; nonce: number } | null;
  onJump: (target: ReferenceJump) => void;
}) {
  const [references, setReferences] = useState<ReferenceEntry[]>([]);
  const [mentions, setMentions] = useState<CitationMention[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expandedKey, setExpandedKey] = useState<string | null>(null);
  const [flashKey, setFlashKey] = useState<string | null>(null);
  const listRef = useRef<HTMLOListElement | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await getReferences(paperId);
      setReferences(data.references);
      setMentions(data.mentions);
      setError(null);
    } catch (err) {
      setReferences([]);
      setMentions([]);
      setError(describeError(err));
    } finally {
      setLoading(false);
    }
  }, [paperId]);

  useEffect(() => {
    void load();
  }, [load]);

  // key → 正文中出现位置（页码 + bbox），用于一键无损跳转
  const mentionsByKey = useMemo(() => {
    const map = new Map<string, CitationMention[]>();
    for (const mention of mentions) {
      const list = map.get(mention.key) ?? [];
      list.push(mention);
      map.set(mention.key, list);
    }
    return map;
  }, [mentions]);

  const ordered = useMemo(() => {
    const withCount = references.map((ref) => ({
      ref,
      hits: mentionsByKey.get(ref.key) ?? [],
    }));
    return withCount.sort((a, b) => (a.ref.index ?? 999) - (b.ref.index ?? 999));
  }, [references, mentionsByKey]);

  // 正文 [12] 触发：滚动到对应条目并保持高亮，直到下一次定位
  useEffect(() => {
    if (!focus) {
      setFlashKey(null);
      return;
    }
    setExpandedKey(focus.key);
    setFlashKey(focus.key);
    listRef.current?.querySelector<HTMLElement>(`[data-ref-key="${focus.key}"]`)?.scrollIntoView({ block: "nearest" });
  }, [focus, ordered]);

  if (loading) {
    return (
      <div className="p-3">
        <Spinner label="解析参考文献与正文引用" />
      </div>
    );
  }

  if (error) {
    return (
      <div className="p-3">
        <ErrorNotice compact message={error} onRetry={() => void load()} />
      </div>
    );
  }

  if (references.length === 0) {
    return (
      <div className="p-3">
        <EmptyState
          compact
          title="未解析到参考文献条目"
          hint="该 PDF 可能缺少规范的 References 章节（常见于扫描件），可在正文中直接检索关键词。"
        />
      </div>
    );
  }

  return (
    <div className="space-y-2 p-3">
      <div className="flex items-center justify-between gap-2">
        <span className="label-caps">参考文献 · {references.length}</span>
        <span className="font-mono text-3xs text-ink-faint">{mentions.length} 处正文引用</span>
      </div>

      <ol ref={listRef} className="divide-y divide-rule border-y border-rule">
        {ordered.map(({ ref, hits }) => {
          const expanded = expandedKey === ref.key;
          const visible = expanded ? hits : hits.slice(0, 2);
          return (
            <li
              key={`${ref.key}-${ref.index ?? "x"}`}
              data-ref-key={ref.key}
              aria-current={flashKey === ref.key ? "true" : undefined}
              className="py-1.5"
              style={
                flashKey === ref.key
                  ? { background: "var(--accent-wash-strong)", boxShadow: "inset 2px 0 0 var(--accent)" }
                  : undefined
              }
            >
              <button
                type="button"
                onClick={() => {
                  const first = hits[0];
                  if (first) onJump({ page: first.page, bbox: first.bbox });
                  else setExpandedKey(expanded ? null : ref.key);
                }}
                disabled={hits.length === 0}
                className="group flex w-full items-baseline gap-2 text-left disabled:cursor-default"
                title={hits.length > 0 ? "跳转到正文引用处并高亮" : "该条目在正文中未被引用"}
              >
                <span className="shrink-0 font-mono text-[9.5px] text-accent">
                  [{ref.key}]
                </span>
                <span className="min-w-0 flex-1 text-[11px] leading-snug text-ink group-hover:underline">
                  {truncate(ref.title || ref.raw, 130)}
                </span>
                {ref.year ? (
                  <span className="shrink-0 font-mono text-[9px] text-ink-faint">{ref.year}</span>
                ) : null}
              </button>

              <div className="mt-1 flex flex-wrap items-center gap-1 pl-6">
                {hits.length === 0 ? (
                  <span className="font-mono text-[9px] text-ink-faint">正文未引用</span>
                ) : (
                  <>
                    {visible.map((mention, index) => (
                      <button
                        key={`${mention.key}-${mention.page}-${index}`}
                        type="button"
                        onClick={() => onJump({ page: mention.page, bbox: mention.bbox })}
                        className="chip hover:border-accent hover:text-accent"
                        title="跳转到该处引用"
                      >
                        p.{mention.page}
                      </button>
                    ))}
                    {hits.length > 2 ? (
                      <button
                        type="button"
                        onClick={() => setExpandedKey(expanded ? null : ref.key)}
                        className="btn btn-quiet px-1 py-0 font-mono text-[9px]"
                      >
                        {expanded ? "收起" : `+${hits.length - 2}`}
                      </button>
                    ) : null}
                  </>
                )}
                {ref.arxiv_id ? <Chip>arXiv:{ref.arxiv_id}</Chip> : null}
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
