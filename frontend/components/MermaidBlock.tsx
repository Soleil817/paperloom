"use client";

import { useEffect, useState } from "react";
import { cssVar } from "@/lib/theme";

/** Mermaid 渲染：仅浏览器端动态加载，渲染失败时回退为源码展示。 */
export default function MermaidBlock({ content }: { content: string }) {
  const [svg, setSvg] = useState<string>("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    setSvg("");
    setError(null);
    void (async () => {
      try {
        const mermaid = (await import("mermaid")).default;
        mermaid.initialize({
          startOnLoad: false,
          securityLevel: "strict",
          theme: "base",
          fontFamily: "var(--font-sans)",
          themeVariables: {
            fontSize: "12px",
            background: "transparent",
            primaryColor: cssVar("--paper-sunken", "#0a0c0f"),
            primaryBorderColor: cssVar("--rule-strong", "#3a3f47"),
            primaryTextColor: cssVar("--ink", "#ece9e2"),
            secondaryColor: cssVar("--accent-soft", "#241f16"),
            tertiaryColor: cssVar("--paper-raised", "#15181d"),
            lineColor: cssVar("--accent-line", "rgba(211,176,115,0.3)"),
            textColor: cssVar("--ink", "#ece9e2"),
            nodeTextColor: cssVar("--ink", "#ece9e2"),
            mainBkg: cssVar("--paper-sunken", "#0a0c0f"),
            clusterBkg: "transparent",
            clusterBorder: cssVar("--rule", "#23262c"),
          },
        });
        const id = `paperloom-mmd-${Math.random().toString(36).slice(2, 9)}`;
        const result = await mermaid.render(id, content);
        if (alive) setSvg(result.svg);
      } catch (err) {
        if (alive) setError(err instanceof Error ? err.message : String(err));
      }
    })();
    return () => {
      alive = false;
    };
  }, [content]);

  if (error) {
    return (
      <div className="space-y-1.5">
        <p className="text-[10.5px] leading-relaxed text-warn">
          Mermaid 渲染失败（{error.slice(0, 120)}），以下为源码。
        </p>
        <pre className="overflow-x-auto rounded-sm border border-rule bg-sunken p-2 font-mono text-[10.5px] leading-relaxed text-ink-muted">
          {content}
        </pre>
      </div>
    );
  }

  if (!svg) {
    return <p className="py-2 text-[10.5px] text-ink-faint">渲染中…</p>;
  }

  return (
    <div
      className="mermaid-block overflow-x-auto rounded-sm border border-rule bg-raised p-2"
      // 内容来自后端 /api/visualize 生成的 Mermaid 源码，经 securityLevel: "strict" 净化
      dangerouslySetInnerHTML={{ __html: svg }}
    />
  );
}
