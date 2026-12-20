"use client";

import { useState } from "react";
import { Chip } from "../ui";

export interface PlanStepState {
  id: string;
  title: string;
  tool: string | null;
  status: string;
  detail?: string;
}

const STATUS_TONE: Record<string, string> = {
  pending: "bg-ink-faint",
  running: "bg-run animate-pulse",
  done: "bg-ok",
  skipped: "bg-ink-faint",
  error: "bg-err",
};

const STATUS_TEXT: Record<string, string> = {
  pending: "等待",
  running: "执行中",
  done: "完成",
  skipped: "跳过",
  error: "失败",
};

/**
 * Agent 规划轨迹：plan → step 状态机可视化。
 * 传入 summary 时（流式已结束）折叠为一行摘要，点击可展开回完整步骤。
 */
export default function PlanTrace({
  planner,
  steps,
  summary,
}: {
  planner?: string;
  steps: PlanStepState[];
  summary?: string | null;
}) {
  const [open, setOpen] = useState(false);

  if (steps.length === 0) return null;

  const collapsed = Boolean(summary) && !open;

  return (
    <section className="mt-2 rounded border border-rule bg-sunken">
      <header
        className={
          "flex items-center justify-between gap-2 px-2 py-1 " +
          (collapsed ? "" : "border-b border-rule")
        }
      >
        {collapsed ? (
          <button
            type="button"
            className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
            onClick={() => setOpen(true)}
            title="展开查看完整执行步骤"
          >
            <span className="dot bg-ok" aria-hidden="true" />
            <span className="truncate font-mono text-[10px] text-ink-muted">{summary}</span>
            <span className="ml-1 shrink-0 font-mono text-[9px] text-ink-faint">展开</span>
          </button>
        ) : (
          <>
            <span className="label-caps">执行计划 · {steps.length} 步</span>
            <div className="flex items-center gap-1">
              {planner ? (
                <Chip tone="accent">
                  {planner === "function_calling" ? "FC 动态规划" : planner === "llm" ? "LLM 规划" : "规则规划"}
                </Chip>
              ) : null}
              {summary ? (
                <button
                  type="button"
                  className="btn btn-quiet px-1 py-0 font-mono text-[9px]"
                  onClick={() => setOpen(false)}
                >
                  收起
                </button>
              ) : null}
            </div>
          </>
        )}
      </header>

      {collapsed ? null : (
        <ol className="px-2 py-1.5">
          {steps.map((step, index) => (
            <li key={step.id} className="flex items-start gap-2 py-[3px]">
              <span className="mt-[7px] font-mono text-[9px] text-ink-faint">
                {`${index + 1}`.padStart(2, "0")}
              </span>
              <span
                className={`mt-[6px] h-[6px] w-[6px] shrink-0 rounded-full ${STATUS_TONE[step.status] ?? "bg-ink-faint"}`}
                aria-hidden="true"
              />
              <div className="min-w-0 flex-1">
                <p
                  className={
                    "text-[11.5px] leading-snug " +
                    (step.status === "skipped" ? "text-ink-faint" : "text-ink")
                  }
                >
                  {step.title}
                </p>
                <div className="flex flex-wrap items-center gap-1.5">
                  {step.tool ? <span className="font-mono text-[9px] text-ink-faint">{step.tool}</span> : null}
                  <span className="font-mono text-[9px] text-ink-faint">
                    {STATUS_TEXT[step.status] ?? step.status}
                  </span>
                  {step.detail ? (
                    <span className="min-w-0 flex-1 truncate text-[9.5px] text-ink-muted">{step.detail}</span>
                  ) : null}
                </div>
              </div>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
