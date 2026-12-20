"use client";

import type { OutlineNode } from "@/lib/api";
import { clamp } from "@/lib/format";
import { EmptyState } from "../ui";

/** 大纲：按 level 缩进，点击页码跳转并把页面滚到该标题的 y 坐标。 */
export default function OutlinePanel({
  outline,
  currentPage,
  onJump,
}: {
  outline: OutlineNode[];
  currentPage: number;
  onJump: (node: OutlineNode) => void;
}) {
  if (outline.length === 0) {
    return (
      <div className="p-3">
        <EmptyState
          compact
          title="未识别到标题树"
          hint="该 PDF 可能为扫描件或版式异常，可通过页码与正文检索定位。"
        />
      </div>
    );
  }

  return (
    <nav className="py-1.5">
      {outline.map((node) => {
        const active = node.page === currentPage;
        const indent = (clamp(node.level, 1, 4) - 1) * 11;
        return (
          <button
            key={node.id}
            type="button"
            onClick={() => onJump(node)}
            className={
              "flex w-full items-baseline gap-2 py-[5px] pr-2.5 text-left transition-colors " +
              (active ? "bg-accent-soft text-accent" : "text-ink hover:bg-sunken")
            }
            style={{ paddingLeft: 10 + indent }}
            title={`${node.title} · p.${node.page}`}
          >
            <span
              className={
                "min-w-0 flex-1 truncate " +
                (clamp(node.level, 1, 4) <= 2 ? "text-[12.5px]" : "text-[11.5px] text-ink-muted")
              }
              style={{ fontWeight: clamp(node.level, 1, 4) === 1 ? 500 : 400 }}
            >
              {node.title}
            </span>
            <span className="shrink-0 font-mono text-[9.5px] text-ink-faint">{node.page}</span>
          </button>
        );
      })}
    </nav>
  );
}
