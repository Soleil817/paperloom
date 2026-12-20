"use client";

import { useEffect, useRef, useState } from "react";
import type { Artifact, GraphResponse } from "@/lib/api";
import MermaidBlock from "../MermaidBlock";
import { GraphCanvas } from "../panels/GraphPanel";
import { Chip } from "../ui";

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (timer.current) window.clearTimeout(timer.current);
    },
    []
  );

  return (
    <button
      type="button"
      className="btn btn-quiet px-1.5 py-0.5 font-mono text-[10px]"
      onClick={() => {
        void (async () => {
          try {
            await navigator.clipboard.writeText(text);
            setCopied(true);
            if (timer.current) window.clearTimeout(timer.current);
            timer.current = window.setTimeout(() => setCopied(false), 1600);
          } catch {
            setCopied(false);
          }
        })();
      }}
    >
      {copied ? "已复制" : "复制"}
    </button>
  );
}

function graphSummary(content: string): string {
  try {
    const parsed: unknown = JSON.parse(content);
    if (parsed && typeof parsed === "object" && "nodes" in parsed && "edges" in parsed) {
      const nodes = (parsed as { nodes: unknown[] }).nodes;
      const edges = (parsed as { edges: unknown[] }).edges;
      return `${Array.isArray(nodes) ? nodes.length : 0} 个节点 · ${Array.isArray(edges) ? edges.length : 0} 条边`;
    }
  } catch {
    return "图谱数据（JSON）";
  }
  return "图谱数据（JSON）";
}

/** 图谱产物内容是 GraphResponse JSON，解析成功即可直接用 ECharts 渲染。 */
function parseGraph(content: string): GraphResponse | null {
  try {
    const parsed: unknown = JSON.parse(content);
    if (
      parsed &&
      typeof parsed === "object" &&
      Array.isArray((parsed as { nodes?: unknown }).nodes) &&
      Array.isArray((parsed as { edges?: unknown }).edges)
    ) {
      return parsed as GraphResponse;
    }
  } catch {
    return null;
  }
  return null;
}

const KIND_LABEL: Record<string, string> = {
  mermaid: "Mermaid",
  tikz: "TikZ",
  graph: "引用图谱",
};

/** Agent 产物面板：Mermaid 渲染成图，引用图谱直接可视化，TikZ 展示可复制源码。 */
export default function ArtifactPanel({
  artifacts,
  onOpenPaper,
}: {
  artifacts: Artifact[];
  onOpenPaper?: (paperId: string) => void;
}) {
  if (artifacts.length === 0) return null;

  return (
    <section className="mt-2 space-y-2">
      <p className="label-caps">产物 · {artifacts.length}</p>
      {artifacts.map((artifact, index) => {
        const graph = artifact.kind === "graph" ? parseGraph(artifact.content) : null;
        return (
          <div key={`${artifact.kind}-${index}`} className="card overflow-hidden">
            <header className="flex items-center justify-between gap-2 border-b border-rule bg-sunken px-2 py-1">
              <div className="flex items-center gap-1.5">
                <Chip tone="accent">{KIND_LABEL[artifact.kind] ?? artifact.kind}</Chip>
                {artifact.kind === "graph" ? (
                  <span className="font-mono text-[9.5px] text-ink-faint">
                    {graphSummary(artifact.content)}
                  </span>
                ) : null}
              </div>
              <CopyButton text={artifact.content} />
            </header>
            <div className="p-2">
              {artifact.kind === "mermaid" ? (
                <MermaidBlock content={artifact.content} />
              ) : graph ? (
                <div className="h-[280px] w-full overflow-hidden rounded-sm border border-rule bg-raised">
                  <GraphCanvas
                    data={graph}
                    large={false}
                    onOpenPaper={onOpenPaper}
                    className="h-full w-full"
                  />
                </div>
              ) : (
                <pre className="max-h-[320px] overflow-auto whitespace-pre rounded-sm border border-rule bg-sunken p-2 font-mono text-[10.5px] leading-relaxed text-ink">
                  {artifact.content}
                </pre>
              )}
            </div>
          </div>
        );
      })}
    </section>
  );
}
