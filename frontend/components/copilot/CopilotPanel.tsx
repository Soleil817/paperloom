"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  describeError,
  streamChat,
  verifyAnswer,
  type Artifact,
  type ChatHistoryMessage,
  type Guardrails,
  type PaperMeta,
  type Source,
  type VerifyResponse,
} from "@/lib/api";
import { formatLatency, percent } from "@/lib/format";
import Markdown from "../Markdown";
import { Chip, EmptyState, StatusDot } from "../ui";
import ArtifactPanel from "./ArtifactPanel";
import ClaimVerify from "./ClaimVerify";
import PlanTrace, { type PlanStepState } from "./PlanTrace";
import SourceList from "./SourceList";

export interface JumpTarget {
  paperId: string;
  page: number;
  bbox?: number[];
}

interface Turn {
  id: string;
  question: string;
  mode: "agent" | "rag";
  planner?: string;
  steps: PlanStepState[];
  answer: string;
  sources: Source[];
  artifacts: Artifact[];
  guardrails?: Guardrails;
  latencyMs?: number;
  streaming: boolean;
  error?: string;
  verify?: VerifyResponse;
  verifying?: boolean;
  verifyError?: string;
}

const EXAMPLES = [
  "这篇论文的核心贡献与实验设置是什么？",
  "画出这批论文的引用图谱，指出基石文献",
  "这篇论文的 Future Work / 局限性有哪些？",
  "把论文里的表格转成 Mermaid 图",
];

function makeId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  return `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

/** 引用标注 [S1] → 可点击锚点，交给 Markdown 渲染成溯源按钮。
 *  兼容后端把引用包在行内代码里的写法（`[S1]`），并跳过围栏代码块。 */
function linkCitations(answer: string): string {
  return answer
    .split(/(```[\s\S]*?```)/g)
    .map((part, index) =>
      index % 2 === 1
        ? part
        : part.replace(/`?\[S(\d+)\]`?/g, (_match, index: string) => `[S${index}](#source-${index})`)
    )
    .join("");
}

function GuardrailsBar({ guardrails }: { guardrails?: Guardrails }) {
  if (!guardrails) return null;
  const structured = guardrails.structured === true;
  const coverage = guardrails.coverage;
  const warnings = guardrails.warnings ?? [];
  const unknown = guardrails.unknown_citations ?? [];
  const ok = structured || (typeof coverage === "number" ? coverage >= 0.6 : true);
  const width = structured
    ? "100%"
    : typeof coverage === "number"
      ? `${Math.round(coverage * 100)}%`
      : "0%";

  return (
    <div className="mt-2 rounded border border-rule bg-sunken px-2 py-1.5">
      <div className="flex items-center gap-2">
        <span className="label-caps shrink-0">Guardrails</span>
        <div className="h-1 flex-1 overflow-hidden rounded-sm bg-sunken">
          <div
            className={"h-full " + (ok ? "bg-ok" : "bg-warn")}
            style={{ width, transition: "width 280ms ease" }}
          />
        </div>
        <span className={"shrink-0 font-mono text-[9.5px] " + (ok ? "text-ok" : "text-warn")}>
          {structured
            ? "结构化溯源"
            : `引用覆盖 ${typeof coverage === "number" ? percent(coverage) : "—"}`}
        </span>
        {structured ? (
          <Chip tone="ok">
            <StatusDot tone="ok" /> 结论可回溯
          </Chip>
        ) : unknown.length > 0 ? (
          <Chip tone="err" title={unknown.join("、")}>
            幻觉引用 {unknown.length}
          </Chip>
        ) : !ok ? (
          <Chip tone="warn">审查未通过</Chip>
        ) : (
          <Chip tone="ok">
            <StatusDot tone="ok" /> 引用可溯源
          </Chip>
        )}
      </div>
      {warnings.length > 0 ? (
        <ul className="mt-1 space-y-0.5">
          {warnings.map((warning) => (
            <li key={warning} className="flex gap-1 text-[10.5px] leading-relaxed text-warn">
              <span>·</span>
              <span>{warning}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

/** 右栏 Copilot：SSE 流式问答 + 规划轨迹 + 溯源卡片 + 可视化产物。 */
export default function CopilotPanel({
  paperId,
  papers,
  onJump,
  preset,
}: {
  paperId: string;
  papers: PaperMeta[];
  onJump: (target: JumpTarget) => void;
  /** 外部节点转交的问题：nonce 变化即填入输入框 */
  preset?: { question: string; nonce: number } | null;
}) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState("");
  const [mode, setMode] = useState<"agent" | "rag">("agent");
  const [scopeIds, setScopeIds] = useState<string[]>([paperId]);
  const [scopeOpen, setScopeOpen] = useState(false);
  const [streaming, setStreaming] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const stickRef = useRef(true);
  const wasStreamingRef = useRef(false);

  useEffect(() => {
    setScopeIds([paperId]);
    setTurns([]);
  }, [paperId]);

  // 图谱里点了外部文献：把问题填进输入框，由用户确认后发送
  useEffect(() => {
    if (preset?.question) setInput(preset.question);
  }, [preset]);

  useEffect(() => {
    const body = bodyRef.current;
    if (!body) return;
    const last = turns[turns.length - 1];
    const wasStreaming = wasStreamingRef.current;
    wasStreamingRef.current = Boolean(last?.streaming);
    if (!last) return;

    if (last.streaming) {
      if (stickRef.current) body.scrollTop = body.scrollHeight;
      return;
    }
    // 流式结束：回到本轮回答开头，避免停在底部的来源区
    if (wasStreaming) {
      const anchor = body.querySelector<HTMLElement>(`[data-answer-id="${last.id}"]`);
      anchor?.scrollIntoView({ block: "start" });
    }
  }, [turns]);

  useEffect(
    () => () => {
      abortRef.current?.abort();
    },
    []
  );

  const patchTurn = useCallback((id: string, patch: (turn: Turn) => Turn) => {
    setTurns((prev) => prev.map((turn) => (turn.id === id ? patch(turn) : turn)));
  }, []);

  const runVerify = useCallback(
    async (turn: Turn) => {
      if (!turn.answer || turn.verifying) return;
      patchTurn(turn.id, (item) => ({ ...item, verifying: true, verifyError: undefined }));
      try {
        const result = await verifyAnswer(turn.answer, turn.sources);
        patchTurn(turn.id, (item) => ({ ...item, verify: result, verifying: false }));
      } catch (error) {
        patchTurn(turn.id, (item) => ({
          ...item,
          verifying: false,
          verifyError: describeError(error),
        }));
      }
    },
    [patchTurn]
  );

  const send = useCallback(
    async (rawQuestion: string) => {
      const question = rawQuestion.trim();
      if (!question || streaming) return;

      const id = makeId();
      const history: ChatHistoryMessage[] = [];
      for (const turn of turns.slice(-3)) {
        history.push({ role: "user", content: turn.question });
        if (turn.answer) history.push({ role: "assistant", content: turn.answer });
      }

      setTurns((prev) => [
        ...prev,
        {
          id,
          question,
          mode,
          steps: [],
          answer: "",
          sources: [],
          artifacts: [],
          streaming: true,
        },
      ]);
      setInput("");
      setStreaming(true);
      stickRef.current = true;

      const controller = new AbortController();
      abortRef.current = controller;

      try {
        await streamChat(
          {
            question,
            paper_ids: scopeIds,
            history,
            mode,
            top_k: 8,
          },
          {
            onPlan: (payload) => {
              patchTurn(id, (turn) => ({
                ...turn,
                planner: payload.planner,
                steps: payload.steps.map((step) => ({
                  id: step.id,
                  title: step.title,
                  tool: step.tool,
                  status: step.status,
                  detail: "",
                })),
              }));
            },
            onStep: (payload) => {
              patchTurn(id, (turn) => ({
                ...turn,
                steps: turn.steps.map((step) =>
                  step.id === payload.id
                    ? { ...step, status: payload.status, detail: payload.detail || step.detail }
                    : step
                ),
              }));
            },
            onArtifact: (artifact) => {
              patchTurn(id, (turn) => ({ ...turn, artifacts: [...turn.artifacts, artifact] }));
            },
            onSources: (sources) => {
              patchTurn(id, (turn) => ({ ...turn, sources }));
            },
            onToken: (text) => {
              patchTurn(id, (turn) => ({ ...turn, answer: turn.answer + text }));
            },
            onFinal: (payload) => {
              patchTurn(id, (turn) => ({
                ...turn,
                // 最终答案以服务端 guardrails 清洗后的版本为准
                answer: payload.answer || turn.answer,
                guardrails: payload.guardrails,
                artifacts: payload.artifacts?.length ? payload.artifacts : turn.artifacts,
                latencyMs: payload.latency_ms,
                streaming: false,
              }));
            },
            onError: (message) => {
              patchTurn(id, (turn) => ({ ...turn, error: message, streaming: false }));
            },
          },
          controller.signal
        );
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") {
          patchTurn(id, (turn) => ({ ...turn, streaming: false, error: "已取消本次生成。" }));
        } else {
          patchTurn(id, (turn) => ({ ...turn, streaming: false, error: describeError(error) }));
        }
      } finally {
        abortRef.current = null;
        setStreaming(false);
      }
    },
    [mode, patchTurn, scopeIds, streaming, turns]
  );

  const toggleScope = (id: string) => {
    setScopeIds((prev) => (prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]));
  };

  const scopeLabel =
    scopeIds.length === 0
      ? "全部论文"
      : scopeIds.length === 1
        ? "当前论文"
        : `${scopeIds.length} 篇论文`;

  return (
    <aside className="flex w-[412px] min-w-[380px] max-w-[440px] shrink-0 flex-col border-l border-rule bg-paper">
      <header className="shrink-0 border-b border-rule px-3 py-2">
        <div className="flex items-baseline justify-between gap-2">
          <div className="flex items-baseline gap-2">
            <h2 className="font-serif text-[14px] leading-none text-ink">Copilot</h2>
            <span className="text-[10px] text-ink-faint">逐句溯源 · 抗幻觉</span>
          </div>
          <button
            type="button"
            className="btn btn-quiet px-1.5 py-0.5 font-mono text-[10px]"
            onClick={() => {
              abortRef.current?.abort();
              setTurns([]);
            }}
            disabled={turns.length === 0 && !streaming}
          >
            清空
          </button>
        </div>

        <div className="mt-2 flex items-center gap-1.5">
          <div className="flex overflow-hidden rounded border border-rule">
            {(["agent", "rag"] as const).map((item) => (
              <button
                key={item}
                type="button"
                onClick={() => setMode(item)}
                className={
                  "px-2 py-[3px] font-mono text-[10px] transition-colors " +
                  (mode === item ? "bg-accent text-[color:var(--on-accent)]" : "bg-raised text-ink-muted hover:bg-sunken")
                }
                title={item === "agent" ? "规划 + 工具调用 + 检索 + 综述" : "直接混合检索问答"}
              >
                {item.toUpperCase()}
              </button>
            ))}
          </div>

          <button
            type="button"
            className="btn px-1.5 py-[3px] text-[10.5px]"
            onClick={() => setScopeOpen((value) => !value)}
            title="选择参与检索的论文范围"
          >
            范围：{scopeLabel}
            <span className="text-ink-faint">{scopeOpen ? "▴" : "▾"}</span>
          </button>

          <span className="ml-auto font-mono text-[9.5px] text-ink-faint">
            {streaming ? "streaming" : `${turns.length} 轮`}
          </span>
        </div>

        {scopeOpen ? (
          <div className="mt-2 max-h-[132px] overflow-y-auto rounded border border-rule bg-raised">
            {papers.length === 0 ? (
              <p className="px-2 py-1.5 text-[11px] text-ink-faint">资料库为空</p>
            ) : (
              papers.map((paper) => (
                <label
                  key={paper.paper_id}
                  className="flex cursor-pointer items-start gap-1.5 border-b border-rule px-2 py-1 last:border-b-0 hover:bg-sunken"
                >
                  <input
                    type="checkbox"
                    className="mt-[3px] h-3 w-3 accent-[var(--accent)]"
                    checked={scopeIds.includes(paper.paper_id)}
                    onChange={() => toggleScope(paper.paper_id)}
                  />
                  <span className="min-w-0 flex-1 truncate text-[11px] text-ink">{paper.title}</span>
                  <span className="shrink-0 font-mono text-[9px] text-ink-faint">{paper.page_count}p</span>
                </label>
              ))
            )}
            <p className="px-2 py-1 text-[9.5px] text-ink-faint">不勾选任何论文时，检索默认覆盖全库。</p>
          </div>
        ) : null}
      </header>

      <div
        ref={bodyRef}
        onScroll={(event) => {
          const body = event.currentTarget;
          stickRef.current = body.scrollHeight - body.scrollTop - body.clientHeight < 72;
        }}
        className="min-h-0 flex-1 space-y-4 overflow-y-auto px-3 py-3"
      >
        {turns.length === 0 ? (
          <div className="space-y-3">
            <EmptyState
              compact
              title="向论文提问，答案逐句落到页码与 bbox"
              hint="Agent 模式会先规划工具调用（检索 / 图谱 / 去重 / Future Work / 表格转图），再基于检索原文综述并标注 [S#] 引用。"
            />
            <div className="space-y-1">
              <p className="label-caps">示例问题</p>
              {EXAMPLES.map((example) => (
                <button
                  key={example}
                  type="button"
                  onClick={() => setInput(example)}
                  className="block w-full border-b border-rule py-1.5 text-left text-[11.5px] leading-snug text-ink-muted transition-colors hover:text-ink"
                >
                  {example}
                </button>
              ))}
            </div>
          </div>
        ) : null}

        {turns.map((turn) => (
          <article key={turn.id} className="border-b border-rule pb-3 last:border-b-0">
            <div className="flex gap-2">
              <span className="mt-[2px] font-mono text-[9.5px] text-ink-faint">Q</span>
              <p className="min-w-0 flex-1 text-[12.5px] leading-relaxed text-ink">{turn.question}</p>
              <Chip>{turn.mode}</Chip>
            </div>

            <div className="mt-2 border-l border-rule pl-2.5">
              {turn.answer ? (
                <div className="mt-2" data-answer-id={turn.id}>
                  <Markdown
                    onCitation={(index) => {
                      const source = turn.sources[index - 1];
                      if (source) onJump({ paperId: source.paper_id, page: source.page, bbox: source.bbox });
                    }}
                  >
                    {linkCitations(turn.answer)}
                  </Markdown>
                </div>
              ) : null}

              {turn.streaming ? (
                <p className="mt-1 flex items-center gap-1.5 text-[10.5px] text-ink-faint">
                  <StatusDot tone="run" pulsing />
                  {turn.answer ? "生成中" : "检索与规划中"}
                </p>
              ) : null}

              {turn.error ? (
                <p className="mt-1.5 text-[11px] leading-relaxed text-err">{turn.error}</p>
              ) : null}

              {turn.latencyMs || turn.sources.length > 0 ? (
                <div className="mt-2 flex flex-wrap items-center gap-1">
                  {turn.latencyMs ? <Chip title="端到端耗时">{formatLatency(turn.latencyMs)}</Chip> : null}
                  <Chip title="本次引用的原文片段数">{turn.sources.length} sources</Chip>
                  {turn.artifacts.length > 0 ? <Chip>{turn.artifacts.length} artifacts</Chip> : null}
                </div>
              ) : null}

              {turn.mode === "agent" ? (
                <PlanTrace
                  planner={turn.planner}
                  steps={turn.steps}
                  summary={
                    !turn.streaming && turn.steps.length > 0
                      ? `已完成 ${turn.steps.filter((step) => step.status === "done").length} 步 · ${
                          turn.latencyMs ? formatLatency(turn.latencyMs) : "—"
                        } · ${
                          turn.planner === "function_calling"
                            ? "FC 动态规划"
                            : turn.planner === "llm"
                              ? "LLM 规划"
                              : "规则规划"
                        }`
                      : null
                  }
                />
              ) : null}

              <GuardrailsBar guardrails={turn.guardrails} />

              {!turn.streaming && turn.answer ? (
                <div className="mt-2 flex items-center gap-1.5">
                  <button
                    type="button"
                    className="btn px-1.5 py-[3px] text-[10.5px]"
                    onClick={() => void runVerify(turn)}
                    disabled={turn.verifying}
                    title="把回答拆成论断，逐条核验原文是否支持"
                  >
                    {turn.verifying ? "核验中…" : turn.verify ? "重新核验" : "逐句核验"}
                  </button>
                  <span className="font-mono text-[9px] text-ink-faint">
                    每条论断 → 原文证据
                  </span>
                </div>
              ) : null}
              {turn.verifyError ? (
                <p className="mt-1 text-[10.5px] leading-relaxed text-err">{turn.verifyError}</p>
              ) : null}
              {turn.verify ? (
                <ClaimVerify result={turn.verify} sources={turn.sources} onJump={onJump} />
              ) : null}

              <ArtifactPanel
                artifacts={turn.artifacts}
                onOpenPaper={(id) => {
                  if (id !== paperId) onJump({ paperId: id, page: 1 });
                }}
              />

              {turn.sources.length > 0 ? (
                <SourceList
                  sources={turn.sources}
                  onJump={(source) => onJump({ paperId: source.paper_id, page: source.page, bbox: source.bbox })}
                />
              ) : null}
            </div>
          </article>
        ))}
      </div>

      <div className="shrink-0 border-t border-rule bg-paper px-2.5 py-2">
        <div className="rounded border border-rule bg-raised focus-within:border-accent">
          <textarea
            value={input}
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                void send(input);
              }
            }}
            rows={2}
            placeholder={
              mode === "agent"
                ? "提问：这篇论文的方法与实验结论？Enter 发送，Shift+Enter 换行"
                : "提问：在所选论文中做了什么？Enter 发送"
            }
            className="w-full resize-none border-0 bg-transparent px-2 py-1.5 text-[12.5px] leading-relaxed text-ink outline-none placeholder:text-ink-faint"
          />
          <div className="flex items-center gap-1.5 border-t border-rule px-1.5 py-1">
            <span className="font-mono text-[9px] text-ink-faint">
              {mode === "agent" ? "plan → tools → rag" : "rag only"} · top_k 8
            </span>
            <div className="ml-auto flex items-center gap-1">
              {streaming ? (
                <button type="button" className="btn px-2 py-[3px] text-[11px]" onClick={() => abortRef.current?.abort()}>
                  停止
                </button>
              ) : null}
              <button
                type="button"
                className="btn btn-primary px-2.5 py-[3px] text-[11px]"
                onClick={() => void send(input)}
                disabled={streaming || input.trim().length === 0}
              >
                发送
              </button>
            </div>
          </div>
        </div>
      </div>
    </aside>
  );
}
