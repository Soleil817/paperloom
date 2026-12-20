"use client";

import { useState } from "react";
import type { Source } from "@/lib/api";
import { truncate } from "@/lib/format";
import { Chip } from "../ui";

/** 溯源来源卡片：展示 chunk → page → bbox，点击即可在正文中高亮。 */
export default function SourceList({
  sources,
  onJump,
  initialVisible = 3,
}: {
  sources: Source[];
  onJump: (source: Source) => void;
  initialVisible?: number;
}) {
  const [expanded, setExpanded] = useState(false);

  if (sources.length === 0) {
    return <p className="text-[11px] text-ink-faint">本次回答没有检索到可溯源的原文片段。</p>;
  }

  const visible = expanded ? sources.slice(0, initialVisible) : [];

  return (
    <div className="mt-2">
      <div className="flex items-center justify-between gap-2 border-t border-rule pt-1.5">
        <button
          type="button"
          className="btn btn-quiet px-1 py-0.5 text-left"
          onClick={() => setExpanded((value) => !value)}
          aria-expanded={expanded}
        >
          <span className="label-caps">来源 · {sources.length}</span>
          <span className="font-mono text-[9.5px] text-ink-faint">{expanded ? "收起" : "展开"}</span>
        </button>
        <span className="font-mono text-[9px] text-ink-faint">点击回答中的 [S#] 可直接定位原文</span>
      </div>

      {expanded ? (
        <ol className="mt-1 divide-y divide-rule border-y border-rule">
          {visible.map((source, index) => (
            <li key={source.chunk_id}>
              <button
                type="button"
                onClick={() => onJump(source)}
                className="group block w-full px-0.5 py-1.5 text-left transition-colors hover:bg-sunken"
                title="跳转到该来源所在页面并高亮 bbox"
              >
                <div className="flex items-baseline gap-2">
                  <span className="shrink-0 font-mono text-[9.5px] text-accent">S{index + 1}</span>
                  <span className="min-w-0 flex-1 truncate font-serif text-[11.5px] text-ink decoration-rule-strong underline-offset-2 group-hover:underline">
                    {source.paper_title || source.paper_id}
                  </span>
                  <span className="shrink-0 font-mono text-[9.5px] text-ink-faint">
                    p.{source.page}
                    {source.page_end !== source.page ? `-${source.page_end}` : ""}
                  </span>
                </div>

                <p className="mt-0.5 line-clamp-2 text-[11px] leading-[1.5] text-ink-muted">
                  {truncate(source.quote.replace(/\s+/g, " "), 180)}
                </p>

                <div className="mt-1 flex items-center gap-1">
                  {source.heading_path.length > 0 ? (
                    <span className="min-w-0 flex-1 truncate font-mono text-[9px] text-ink-faint">
                      {source.heading_path.join(" › ")}
                    </span>
                  ) : (
                    <span className="flex-1" />
                  )}
                  <span className="shrink-0 font-mono text-[9px] text-ink-faint">{source.score.toFixed(3)}</span>
                  <Chip tone={source.retriever === "dense" ? "accent" : "neutral"}>{source.retriever}</Chip>
                </div>
              </button>
            </li>
          ))}
        </ol>
      ) : null}

      {expanded && sources.length > initialVisible ? (
        <button
          type="button"
          className="btn btn-quiet mt-1 px-1 py-0 font-mono text-[9.5px]"
          onClick={() => setExpanded(false)}
        >
          另有 {sources.length - initialVisible} 条来源，点击回答 [S#] 可逐一跳转
        </button>
      ) : null}
    </div>
  );
}
