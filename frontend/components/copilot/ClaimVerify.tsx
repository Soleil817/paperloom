"use client";

import type { ClaimCheck, Source, VerifyResponse } from "@/lib/api";
import { Chip, StatusDot, type Tone } from "../ui";

const STATUS: Record<ClaimCheck["status"], { label: string; tone: Tone; text: string }> = {
  supported: { label: "支持", tone: "ok", text: "text-ok" },
  weak: { label: "待核", tone: "warn", text: "text-warn" },
  unsupported: { label: "无据", tone: "err", text: "text-err" },
  contradicted: { label: "冲突", tone: "err", text: "text-err" },
};

/** 逐句核验结果：每条论断的状态、理由与可跳转的原位证据。 */
export default function ClaimVerify({
  result,
  sources,
  onJump,
}: {
  result: VerifyResponse;
  sources: Source[];
  onJump: (target: { paperId: string; page: number; bbox?: number[] }) => void;
}) {
  const { summary, claims, mode } = result;
  return (
    <div className="mt-2 rounded border border-rule bg-sunken px-2 py-1.5">
      <div className="flex flex-wrap items-center gap-1">
        <span className="label-caps">逐句核验</span>
        <Chip tone="ok">{summary.supported} 支持</Chip>
        {summary.weak > 0 ? <Chip tone="warn">{summary.weak} 待核</Chip> : null}
        {summary.unsupported > 0 ? <Chip tone="err">{summary.unsupported} 无据</Chip> : null}
        {summary.contradicted > 0 ? <Chip tone="err">{summary.contradicted} 冲突</Chip> : null}
        <span className="ml-auto font-mono text-[9px] text-ink-faint">
          {mode === "llm" ? "LLM 判定" : "离线词面判定"}
        </span>
      </div>

      <ol className="mt-1.5 space-y-1">
        {claims.map((claim) => {
          const meta = STATUS[claim.status];
          const source = claim.source_index ? sources[claim.source_index - 1] : undefined;
          return (
            <li key={claim.id} className="rounded border border-rule bg-raised px-1.5 py-1">
              <div className="flex items-start gap-1.5">
                <span className="mt-[5px]">
                  <StatusDot tone={meta.tone} />
                </span>
                <p className="min-w-0 flex-1 text-[11px] leading-relaxed text-ink">{claim.claim}</p>
                <span className={"shrink-0 font-mono text-[9px] " + meta.text}>{meta.label}</span>
              </div>
              <div className="mt-1 flex items-start gap-1.5 pl-2.5">
                <span className="min-w-0 flex-1 text-[10px] leading-relaxed text-ink-faint">
                  {claim.reason}
                </span>
                {source ? (
                  <button
                    type="button"
                    className="link-quiet shrink-0 text-[10px]"
                    onClick={() =>
                      onJump({ paperId: source.paper_id, page: source.page, bbox: source.bbox })
                    }
                    title="跳到该论断对应的原文位置"
                  >
                    p.{claim.page} 证据
                  </button>
                ) : null}
              </div>
              {claim.evidence && claim.status !== "supported" ? (
                <p className="mt-1 border-l border-rule pl-1.5 text-[10px] leading-relaxed text-ink-faint">
                  “{claim.evidence}”
                </p>
              ) : null}
            </li>
          );
        })}
      </ol>
    </div>
  );
}
