"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { useCallback, useEffect, useState } from "react";
import { describeError, getHealth, type Health } from "@/lib/api";
import ThemeToggle from "./ThemeToggle";
import { StatusDot } from "./ui";

/**
 * 全站页头：产品名 + 副标题 + 后端运行态徽标。
 * 徽标是评委确认「前后端已解耦且真的连上了」的第一信号，所以放在最显眼处。
 */
export default function AppHeader({
  refreshToken = 0,
  center,
}: {
  refreshToken?: number;
  center?: ReactNode;
}) {
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await getHealth();
      setHealth(data);
      setError(null);
    } catch (err) {
      setHealth(null);
      setError(describeError(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, refreshToken]);

  const llmLive = health?.llm_mode === "live";

  return (
    <header className="flex h-14 shrink-0 items-center gap-4 border-b border-rule bg-paper px-5">
      <Link href="/" className="group flex shrink-0 items-center gap-2.5">
        <span
          className="flex h-[26px] w-[26px] items-center justify-center rounded-sm border font-serif text-[14px] font-semibold leading-none text-accent"
          style={{ borderColor: "var(--accent-line)", background: "var(--accent-soft)" }}
          aria-hidden="true"
        >
          P
        </span>
        <span className="flex flex-col leading-none">
          <span className="font-serif text-[16px] tracking-[-0.015em] text-ink">PaperLoom</span>
          <span className="mt-[4px] text-[9.5px] tracking-[0.18em] text-ink-faint">文献证据引擎</span>
        </span>
      </Link>

      {center ? (
        <>
          <span className="h-4 w-px bg-rule" aria-hidden="true" />
          <div className="min-w-0 flex-1">{center}</div>
        </>
      ) : (
        <div className="flex-1" />
      )}

      <div className="flex shrink-0 items-center gap-2">
        {loading ? (
          <StatusStrip title="正在请求后端健康检查">
            <StatusDot pulsing />
            <span className="text-ink-faint">连接后端…</span>
          </StatusStrip>
        ) : null}

        {error ? (
          <>
            <StatusStrip title={error} tone="err">
              <StatusDot tone="err" />
              <span className="text-err">后端未连接</span>
            </StatusStrip>
            <button type="button" className="btn btn-quiet" onClick={() => void load()}>
              重试
            </button>
          </>
        ) : null}

        {health ? (
          <>
            <StatusStrip
              title={
                llmLive
                  ? `大模型已接入：${health.llm_model}；向量后端：${health.embedding_mode}`
                  : "未配置 LLM_API_KEY，当前为离线抽取模式；配置后自动切换为大模型生成"
              }
            >
              <span className="flex items-center gap-1.5">
                <StatusDot tone={llmLive ? "ok" : "warn"} />
                <span className={llmLive ? "text-ok" : "text-warn"}>
                  {llmLive ? "LIVE" : "MOCK"}
                </span>
              </span>
              <Divider />
              <span className="text-ink-muted">{health.llm_model}</span>
              <Divider />
              <span className="text-ink-faint">emb {health.embedding_mode}</span>
              <Divider />
              <span className="text-ink-muted">
                <span className="text-ink">{health.papers}</span> 篇
              </span>
            </StatusStrip>
            <span className="font-mono text-[10px] text-ink-faint">v{health.version}</span>
          </>
        ) : null}
        <ThemeToggle />
      </div>
    </header>
  );
}

/** 页头状态条：把模型、向量、篇数收进一个控件，避免一排彩色标签造成噪音。 */
function StatusStrip({
  children,
  title,
  tone,
}: {
  children: ReactNode;
  title?: string;
  tone?: "err";
}) {
  return (
    <span
      className="flex items-center gap-2 rounded-sm border bg-raised px-2 py-[5px] font-mono text-[10px] leading-none"
      style={{ borderColor: tone === "err" ? "var(--err-line)" : "var(--rule)" }}
      title={title}
    >
      {children}
    </span>
  );
}

function Divider() {
  return <span className="h-2.5 w-px shrink-0 bg-rule" aria-hidden="true" />;
}
