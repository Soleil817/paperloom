/** 通用展示组件：保持全站加载 / 错误 / 空状态的视觉一致。 */

import type { ReactNode } from "react";
import { classNames } from "@/lib/format";

export type Tone = "neutral" | "accent" | "ok" | "warn" | "err" | "run";

const TONE_TEXT: Record<Tone, string> = {
  neutral: "text-ink-faint",
  accent: "text-accent",
  ok: "text-ok",
  warn: "text-warn",
  err: "text-err",
  run: "text-run",
};

const TONE_BG: Record<Tone, string> = {
  neutral: "bg-ink-faint",
  accent: "bg-accent",
  ok: "bg-ok",
  warn: "bg-warn",
  err: "bg-err",
  run: "bg-run",
};

export function StatusDot({ tone = "neutral", pulsing = false }: { tone?: Tone; pulsing?: boolean }) {
  return (
    <span
      className={classNames("dot", TONE_BG[tone], pulsing && "animate-pulse")}
      aria-hidden="true"
    />
  );
}

export function Chip({
  children,
  tone = "neutral",
  title,
  className,
}: {
  children: ReactNode;
  tone?: Tone;
  title?: string;
  className?: string;
}) {
  return (
    <span className={classNames("chip", TONE_TEXT[tone], className)} title={title}>
      {children}
    </span>
  );
}

export function SectionLabel({ children, extra }: { children: ReactNode; extra?: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-2">
      <span className="label-caps">{children}</span>
      {extra ? <span className="font-mono text-3xs text-ink-faint">{extra}</span> : null}
    </div>
  );
}

export function Spinner({ label = "读取中" }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 py-3 text-[12px] text-ink-faint">
      <span className="h-2.5 w-2.5 animate-spin rounded-full border border-rule-strong border-t-ink-muted" />
      <span>{label}…</span>
    </div>
  );
}

export function LoadingBlock({ label }: { label?: string }) {
  return (
    <div className="flex h-full min-h-[120px] items-center justify-center">
      <Spinner label={label} />
    </div>
  );
}

export function ErrorNotice({
  message,
  onRetry,
  compact = false,
}: {
  message: string;
  onRetry?: () => void;
  compact?: boolean;
}) {
  return (
    <div
      className={classNames(
        "rounded border border-rule bg-raised",
        compact ? "px-2.5 py-2" : "px-3.5 py-3"
      )}
    >
      <div className="flex items-start gap-2">
        <span className="mt-[6px] h-1.5 w-1.5 shrink-0 rounded-full bg-err" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className={classNames("text-err", compact ? "text-[11.5px]" : "text-[12.5px]")}>
            {message}
          </p>
          <p className="mt-1 text-[11px] text-ink-faint">
            若后端尚未启动，可在 paperloom/backend 下执行
            <code className="mx-1 rounded-sm border border-rule bg-sunken px-1 font-mono text-[10.5px]">
              uvicorn app.main:app --port 8000
            </code>
            后重试。
          </p>
        </div>
        {onRetry ? (
          <button type="button" className="btn shrink-0" onClick={onRetry}>
            重试
          </button>
        ) : null}
      </div>
    </div>
  );
}

export function EmptyState({
  title,
  hint,
  action,
  compact = false,
}: {
  title: string;
  hint?: string;
  action?: ReactNode;
  compact?: boolean;
}) {
  return (
    <div
      className={classNames(
        "rounded border border-dashed border-rule-strong text-center",
        compact ? "px-3 py-5" : "px-6 py-10"
      )}
    >
      <p className="font-serif text-[13px] text-ink-muted">{title}</p>
      {hint ? <p className="mx-auto mt-1.5 max-w-[42ch] text-[11.5px] leading-relaxed text-ink-faint">{hint}</p> : null}
      {action ? <div className="mt-3 flex justify-center">{action}</div> : null}
    </div>
  );
}

export function MetaRow({ items }: { items: Array<string | false | null | undefined> }) {
  const visible = items.filter((item): item is string => Boolean(item));
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[10.5px] text-ink-faint">
      {visible.map((item, index) => (
        <span key={`${item}-${index}`} className="whitespace-nowrap">
          {item}
        </span>
      ))}
    </div>
  );
}
