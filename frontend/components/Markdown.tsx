"use client";

import ReactMarkdown from "react-markdown";
import type { Components } from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";

/**
 * 回答正文渲染：GitHub 风格 Markdown + KaTeX 行内/块级公式。
 * `[S3]` 引用标注会被上游改写成 `#source-3` 锚点，点击即定位原文 bbox。
 */
export default function Markdown({
  children,
  onCitation,
}: {
  children: string;
  onCitation?: (index: number) => void;
}) {
  const components: Components = {
    a: ({ href, children: linkChildren }) => {
      if (href && href.startsWith("#source-")) {
        const index = Number.parseInt(href.replace("#source-", ""), 10);
        return (
          <button
            type="button"
            onClick={() => {
              if (Number.isFinite(index)) onCitation?.(index);
            }}
            className="mx-[1px] inline-flex translate-y-[-1px] items-center rounded-sm border border-accent bg-accent-soft px-[3px] font-mono text-[9.5px] leading-[14px] text-accent transition-colors hover:bg-accent hover:text-[color:var(--on-accent)]"
            title="跳转到该来源的原文位置"
          >
            {`[${linkChildren}]`}
          </button>
        );
      }
      return (
        <a href={href} target="_blank" rel="noreferrer noopener">
          {linkChildren}
        </a>
      );
    },
  };

  return (
    <div className="md">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkMath]}
        rehypePlugins={[rehypeKatex]}
        components={components}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
