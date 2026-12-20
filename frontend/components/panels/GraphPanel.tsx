"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as echarts from "echarts/core";
import { GraphChart } from "echarts/charts";
import { LegendComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { ComposeOption } from "echarts/core";
import type { GraphSeriesOption } from "echarts/charts";
import type { LegendComponentOption, TooltipComponentOption } from "echarts/components";
import { describeError, getGraph, getOpenAlex, type GraphNode, type GraphResponse, type OpenAlexEnrichment } from "@/lib/api";
import { cssVar } from "@/lib/theme";
import { Chip, EmptyState, ErrorNotice, Spinner } from "../ui";

echarts.use([GraphChart, LegendComponent, TooltipComponent, CanvasRenderer]);

type GraphOption = ComposeOption<GraphSeriesOption | LegendComponentOption | TooltipComponentOption>;

/** Canvas 渲染器无法解析 CSS 变量，渲染前统一读取当前主题调色板。 */
function palette() {
  return {
    raised: cssVar("--paper-raised", "#15181d"),
    ink: cssVar("--ink", "#ece9e2"),
    muted: cssVar("--ink-muted", "#a5a29b"),
    faint: cssVar("--ink-faint", "#6f6d68"),
    rule: cssVar("--rule", "#23262c"),
    seed: cssVar("--run", "#82b7e0"),
    reference: cssVar("--ok", "#74c08f"),
    external: cssVar("--accent", "#d3b073"),
    link: cssVar("--accent-line", "rgba(211,176,115,0.3)"),
    similar: cssVar("--ok-line", "rgba(116,192,143,0.34)"),
  };
}

function kindColor(kind: GraphNode["kind"]): string {
  const theme = palette();
  if (kind === "seed") return theme.seed;
  if (kind === "reference") return theme.reference;
  return theme.external;
}

const KIND_LABEL: Record<GraphNode["kind"], string> = {
  seed: "种子论文",
  reference: "库内文献",
  external: "外部参考文献",
};

const KINDS = ["seed", "reference", "external"] as const;

/** 按中心性把节点分成核心 / 次要 / 边缘三档，颜色深浅表示重要程度。 */
type Tier = "core" | "secondary" | "minor";

const TIER_LABEL: Record<Tier, string> = {
  core: "核心文献",
  secondary: "次要文献",
  minor: "边缘文献",
};

const TIER_WEIGHT: Record<Tier, number> = { core: 1, secondary: 0.55, minor: 0.3 };

/** 把 #rgb / #rrggbb / rgb() / rgba() 解析成 RGB 三元组，解析失败返回 null。 */
function parseRgb(value: string): [number, number, number] | null {
  const text = value.trim();
  const hex = text.match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i);
  if (hex) {
    const digits = hex[1].length === 3 ? hex[1].split("").map((d) => d + d).join("") : hex[1];
    return [
      parseInt(digits.slice(0, 2), 16),
      parseInt(digits.slice(2, 4), 16),
      parseInt(digits.slice(4, 6), 16),
    ];
  }
  const rgb = text.match(/^rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)/i);
  if (rgb) return [Number(rgb[1]), Number(rgb[2]), Number(rgb[3])];
  return null;
}

/** weight=1 保持原色；越小越向画布背景色靠拢，形成「深浅」层次。 */
function shadeToward(color: string, weight: number, backdrop: string): string {
  const base = parseRgb(color);
  const back = parseRgb(backdrop);
  if (!base || !back) return color;
  const mixed = base.map((channel, index) => Math.round(channel * weight + back[index] * (1 - weight)));
  return `rgb(${mixed[0]}, ${mixed[1]}, ${mixed[2]})`;
}

type MetricKey = "pagerank" | "betweenness" | "citations";

const METRICS: Array<{ key: MetricKey; label: string; pick: (node: GraphNode) => number; format: (value: number) => string }> = [
  { key: "pagerank", label: "PageRank", pick: (node) => node.score, format: (value) => value.toFixed(3) },
  {
    key: "betweenness",
    label: "介数中心性",
    pick: (node) => node.betweenness ?? 0,
    format: (value) => value.toFixed(3),
  },
  { key: "citations", label: "共被引", pick: (node) => node.citations, format: (value) => `${value} 次` },
];

/** 统一构建 option：小尺寸只给 seed 节点打标签，全屏才显示全部标签。 */
function buildOption(data: GraphResponse, large: boolean, metric: MetricKey = "pagerank"): GraphOption {
  const theme = palette();
  const nodes = data.nodes;
  const pick = METRICS.find((item) => item.key === metric)?.pick ?? ((node: GraphNode) => node.score);
  const maxScore = Math.max(...nodes.map((node) => pick(node)), 0.0001);
  // 按当前指标排名分层：前 20% 核心、接下来 30% 次要、其余边缘，颜色越浅越次要
  const rankedNodes = [...nodes].sort((a, b) => pick(b) - pick(a));
  const coreCut = Math.max(1, Math.ceil(rankedNodes.length * 0.2));
  const secondaryCut = Math.max(coreCut + 1, Math.ceil(rankedNodes.length * 0.5));
  const tierById = new Map<string, Tier>();
  rankedNodes.forEach((node, index) => {
    tierById.set(node.id, index < coreCut ? "core" : index < secondaryCut ? "secondary" : "minor");
  });
  // ECharts 以 id/name 作为节点唯一键，重名会直接抛错，这里对重名追加短后缀
  const usedNames = new Set<string>();
  const uniqueName = (node: GraphNode): string => {
    const base = node.label || node.id;
    if (!usedNames.has(base)) {
      usedNames.add(base);
      return base;
    }
    const fallback = `${base} (${node.id.slice(-4)})`;
    usedNames.add(fallback);
    return fallback;
  };

  return {
    animationDuration: large ? 320 : 260,
    animationDurationUpdate: large ? 220 : 180,
    animationEasingUpdate: "cubicOut",
    tooltip: {
      trigger: "item",
      backgroundColor: theme.raised,
      borderColor: theme.rule,
      borderWidth: 1,
      padding: [7, 9],
      textStyle: { color: theme.ink, fontSize: large ? 12 : 11, fontFamily: "inherit" },
      extraCssText: "border-radius:3px;",
      formatter: (params: unknown) => {
        const p = params as { dataType?: string; dataIndex?: number };
        if (p.dataType !== "node" || typeof p.dataIndex !== "number") return "";
        const node = nodes[p.dataIndex];
        if (!node) return "";
        const tier = tierById.get(node.id) ?? "secondary";
        return [
          `<div style="max-width:280px;font-family:serif;font-size:${large ? 13 : 12}px;line-height:1.5">${node.label}</div>`,
          `<div style="margin-top:4px;color:${theme.muted};font-size:10.5px">${KIND_LABEL[node.kind]} · ${TIER_LABEL[tier]} · ${node.role}</div>`,
          `<div style="margin-top:2px;color:${theme.faint};font-size:10px">PR ${node.score.toFixed(4)} · 介数 ${(node.betweenness ?? 0).toFixed(3)} · 被引 ${node.citations}${node.year ? ` · ${node.year}` : ""}</div>`,
        ].join("");
      },
    },
    legend: {
      top: 0,
      left: 0,
      itemWidth: large ? 10 : 8,
      itemHeight: large ? 10 : 8,
      itemGap: large ? 16 : 12,
      data: KINDS.map((kind) => KIND_LABEL[kind]),
      textStyle: { color: theme.muted, fontSize: large ? 11 : 10, fontFamily: "inherit" },
    },
    series: [
      {
        type: "graph",
        layout: "force",
        roam: true,
        draggable: true,
        top: large ? 30 : 26,
        emphasis: { focus: "adjacency", label: { show: true } },
        force: {
          initLayout: "circular",
          repulsion: large ? 520 : 260,
          gravity: 0.06,
          edgeLength: large ? [90, 220] : [50, 130],
          friction: 0.18,
        },
        label: {
          show: true,
          position: "bottom",
          distance: 4,
          color: theme.muted,
          fontSize: large ? 11 : 9.5,
          fontFamily: "inherit",
          width: large ? 150 : 96,
          overflow: "truncate",
        },
        lineStyle: { color: theme.link, width: 1, curveness: 0.08 },
        categories: KINDS.map((kind) => ({
          name: KIND_LABEL[kind],
          itemStyle: { color: kindColor(kind) },
        })),
        data: nodes.map((node) => {
          const tier = tierById.get(node.id) ?? "secondary";
          return {
            id: node.id,
            name: uniqueName(node),
            value: pick(node),
            category: KINDS.indexOf(node.kind),
            symbolSize: (large ? 13 : 10) + (large ? 26 : 22) * Math.sqrt(pick(node) / maxScore),
            itemStyle: {
              color: shadeToward(kindColor(node.kind), TIER_WEIGHT[tier], theme.raised),
              borderWidth: tier === "core" ? 1.5 : 0,
              borderColor: theme.raised,
            },
            // 小尺寸下只保留 seed 标签，避免力导向图标签重叠
            label: {
              show: large ? true : node.kind === "seed",
              color: tier === "core" ? theme.ink : tier === "secondary" ? theme.muted : theme.faint,
            },
          };
        }),
        edges: data.edges.map((edge) => ({
          source: edge.source,
          target: edge.target,
          value: edge.weight,
          lineStyle: {
            type: edge.kind === "similar" ? "dashed" : "solid",
            width: edge.kind === "similar" ? 1 : Math.min(2.4, 0.8 + edge.weight * 0.35),
            color: edge.kind === "similar" ? theme.similar : theme.link,
          },
        })),
      },
    ],
  };
}

/** 单个 ECharts 画布：尺寸变化自适应，点击 seed 节点回调。 */
export function GraphCanvas({
  data,
  large,
  metric = "pagerank",
  onOpenPaper,
  onSelectNode,
  className,
}: {
  data: GraphResponse;
  large: boolean;
  metric?: MetricKey;
  onOpenPaper?: (paperId: string) => void;
  onSelectNode?: (node: GraphNode) => void;
  className?: string;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const nodesRef = useRef<GraphNode[]>(data.nodes);
  const openRef = useRef(onOpenPaper);
  const selectRef = useRef(onSelectNode);

  useEffect(() => {
    openRef.current = onOpenPaper;
  }, [onOpenPaper]);

  useEffect(() => {
    selectRef.current = onSelectNode;
  }, [onSelectNode]);

  useEffect(() => {
    nodesRef.current = data.nodes;
    const container = containerRef.current;
    if (!container) return;

    // StrictMode 下 effect 可能重复执行，先清理已有实例避免重复初始化
    echarts.getInstanceByDom(container)?.dispose();
    const chart = echarts.init(container, undefined, { renderer: "canvas" });
    chart.setOption(buildOption(data, large, metric), true);

    const handleClick = (params: unknown): void => {
      const p = params as { dataType?: string; dataIndex?: number };
      if (p.dataType !== "node" || typeof p.dataIndex !== "number") return;
      const node = nodesRef.current[p.dataIndex];
      if (!node) return;
      if (node.paper_id) {
        openRef.current?.(node.paper_id);
      } else {
        selectRef.current?.(node);
      }
    };
    chart.on("click", handleClick);

    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(container);

    return () => {
      observer.disconnect();
      chart.off("click", handleClick);
      chart.dispose();
    };
  }, [data, large, metric]);

  return <div ref={containerRef} className={className} />;
}

/** 局域引用图谱：力导向布局，节点大小按 PageRank，颜色区分节点类型。 */
export default function GraphPanel({
  paperIds,
  currentPaperId,
  onOpenPaper,
  onAskCopilot,
  active = true,
}: {
  paperIds: string[];
  currentPaperId: string;
  onOpenPaper: (paperId: string) => void;
  /** 外部参考文献没有原文，交给 Copilot 去检索 */
  onAskCopilot?: (question: string) => void;
  /** Tab 是否可见：隐藏时不初始化图表，避免 0 尺寸告警 */
  active?: boolean;
}) {
  const [data, setData] = useState<GraphResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [metric, setMetric] = useState<MetricKey>("pagerank");
  const [openAlex, setOpenAlex] = useState<OpenAlexEnrichment | null>(null);
  const [selected, setSelected] = useState<GraphNode | null>(null);
  const key = paperIds.join(",");

  const load = useCallback(async () => {
    if (!key) return;
    setLoading(true);
    try {
      const result = await getGraph(key.split(","), "pagerank");
      setData(result);
      setError(null);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setLoading(false);
    }
  }, [key]);

  useEffect(() => {
    void load();
  }, [load]);

  // OpenAlex 外部引用：按当前论文补齐被引数与高被引参考文献
  useEffect(() => {
    let alive = true;
    setOpenAlex(null);
    if (!currentPaperId) return;
    getOpenAlex(currentPaperId)
      .then((payload) => {
        if (alive) setOpenAlex(payload);
      })
      .catch(() => {
        if (alive) setOpenAlex(null);
      });
    return () => {
      alive = false;
    };
  }, [currentPaperId]);

  // 全屏遮罩：Esc 退出
  useEffect(() => {
    if (!expanded) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setExpanded(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [expanded]);

  const topNodes = useMemo(() => {
    if (!data) return [];
    const pick = METRICS.find((item) => item.key === metric)?.pick ?? ((node: GraphNode) => node.score);
    return [...data.nodes].sort((a, b) => pick(b) - pick(a)).slice(0, 6);
  }, [data, metric]);

  const openPaper = useCallback(
    (id: string) => {
      setExpanded(false);
      onOpenPaper(id);
    },
    [onOpenPaper]
  );

  // 外部参考文献：没有原文可跳转，改为就地看指标并交给 Copilot 检索
  const externalCard = selected ? (
    <div className="rounded border border-rule bg-raised p-2.5">
      <div className="flex items-start justify-between gap-2">
        <span className="text-[12px] leading-snug text-ink">{selected.label}</span>
        <button
          type="button"
          className="shrink-0 font-mono text-[10px] text-ink-faint hover:text-ink"
          onClick={() => setSelected(null)}
        >
          关闭
        </button>
      </div>
      <p className="mt-1 font-mono text-[10px] text-ink-faint">
        {selected.year ?? "年份未知"} · 被引 {selected.citations} 次 · PR {selected.score.toFixed(4)} · 介数{" "}
        {selected.betweenness.toFixed(3)}
      </p>
      <p className="mt-1 text-[10.5px] leading-relaxed text-ink-faint">外部参考文献（未入库），没有可跳转的原文。</p>
      <button
        type="button"
        className="btn mt-2 px-2 py-[3px] text-[11px]"
        onClick={() =>
          onAskCopilot?.(
            `帮我检索并总结这篇文献：${selected.label}${selected.year ? `（${selected.year}）` : ""}，重点说明它解决什么问题、核心方法与结论。`
          )
        }
      >
        用 Copilot 检索这篇
      </button>
    </div>
  ) : null;

  return (
    <div className="space-y-3 p-3">
      <div className="flex items-baseline justify-between gap-2">
        <span className="label-caps">引用图谱</span>
        <div className="flex items-center gap-1.5">
          <span className="font-mono text-3xs text-ink-faint">
            {data?.nodes.length ?? 0} 节点 / {data?.edges.length ?? 0} 边
          </span>
          <button
            type="button"
            className="btn px-1.5 py-0 text-[10px]"
            onClick={() => setExpanded(true)}
            disabled={!data || data.nodes.length === 0}
            title="全屏查看（滚轮缩放 / 拖拽平移）"
          >
            放大
          </button>
        </div>
      </div>

      <div className="flex overflow-hidden rounded border border-rule">
        {METRICS.map((item) => (
          <button
            key={item.key}
            type="button"
            onClick={() => setMetric(item.key)}
            className={
              "flex-1 px-1.5 py-[3px] font-mono text-[9.5px] transition-colors " +
              (metric === item.key
                ? "bg-accent text-[color:var(--on-accent)]"
                : "bg-raised text-ink-muted hover:bg-sunken")
            }
            title={item.key === "betweenness" ? "介数中心性：识别跨引用簇的桥接文献" : item.label}
          >
            {item.label}
          </button>
        ))}
      </div>

      {loading && !data ? <Spinner label="构建引用图谱" /> : null}
      {error ? <ErrorNotice compact message={error} onRetry={() => void load()} /> : null}

      {data && data.insights.length > 0 ? (
        <ul className="space-y-1 border-l border-rule-strong pl-2.5">
          {data.insights.map((insight) => (
            <li key={insight} className="text-[11px] leading-relaxed text-ink-muted">
              {insight}
            </li>
          ))}
        </ul>
      ) : null}

      {openAlex?.available ? (
        <div className="rounded border border-rule bg-raised px-2 py-1.5">
          <div className="flex items-baseline justify-between gap-2">
            <span className="label-caps">OpenAlex 外部引用</span>
            <span className="font-mono text-[9.5px] text-ink-faint">
              被引 {openAlex.cited_by_count ?? "—"} · 参考文献 {openAlex.referenced_works_count ?? "—"}
            </span>
          </div>
          {openAlex.top_references.length > 0 ? (
            <ol className="mt-1 space-y-0.5">
              {openAlex.top_references.slice(0, 4).map((reference) => (
                <li
                  key={`${reference.title}-${reference.year ?? ""}`}
                  className="truncate text-[10.5px] leading-relaxed text-ink-muted"
                  title={`${reference.title}${reference.doi ? ` · ${reference.doi}` : ""}`}
                >
                  {reference.year ? `${reference.year} · ` : ""}
                  {reference.title}
                  {reference.cited_by_count != null ? `（被引 ${reference.cited_by_count}）` : ""}
                </li>
              ))}
            </ol>
          ) : null}
        </div>
      ) : null}
      {openAlex && !openAlex.available ? (
        <p className="text-[10px] leading-relaxed text-ink-faint">OpenAlex：{openAlex.reason}</p>
      ) : null}

      <div className="relative h-[300px] w-full rounded border border-rule bg-raised">
        {active && data && data.nodes.length > 0 ? (
          <GraphCanvas
            data={data}
            large={false}
            metric={metric}
            onOpenPaper={onOpenPaper}
            onSelectNode={setSelected}
            className="h-full w-full"
          />
        ) : (
          <div className="absolute inset-0 flex items-center justify-center">
            <p className="text-[11.5px] text-ink-faint">{loading ? "构建中…" : "暂无可视化节点"}</p>
          </div>
        )}
      </div>

      {data && data.nodes.length === 0 ? (
        <EmptyState compact title="图谱为空" hint="该论文未解析出参考文献条目，或参考文献标题无法归一化。" />
      ) : null}

      {topNodes.length > 0 ? (
        <div className="space-y-1">
          <p className="label-caps">中心性排序 · {METRICS.find((item) => item.key === metric)?.label ?? "PageRank"}</p>
          <ol className="divide-y divide-rule border-y border-rule">
            {topNodes.map((node) => (
              <li key={node.id}>
                <button
                  type="button"
                  onClick={() => {
                    if (node.paper_id) {
                      onOpenPaper(node.paper_id);
                    } else {
                      setSelected(node);
                    }
                  }}
                  className="flex w-full items-baseline gap-2 py-1.5 text-left"
                  title={
                    node.paper_id === currentPaperId
                      ? "当前论文"
                      : node.paper_id
                        ? "点击打开该论文"
                        : "外部参考文献：点击查看指标并交给 Copilot"
                  }
                >
                  <span
                    className="dot mt-[5px] shrink-0"
                    style={{ backgroundColor: kindColor(node.kind) }}
                    aria-hidden="true"
                  />
                  <span className="min-w-0 flex-1 truncate text-[11.5px] text-ink">{node.label}</span>
                  <span className="shrink-0 font-mono text-[9.5px] text-ink-faint">
                    {(METRICS.find((item) => item.key === metric)?.format ?? ((value: number) => value.toFixed(3)))(
                      (METRICS.find((item) => item.key === metric)?.pick ?? ((node: GraphNode) => node.score))(node)
                    )}
                  </span>
                </button>
              </li>
            ))}
          </ol>
        </div>
      ) : null}

      {externalCard}

      <div className="flex flex-wrap gap-1">
        <Chip>颜色 = 文献类型</Chip>
        <Chip>深浅 = 重要性（深 → 浅）</Chip>
        <Chip>节点大小 = {METRICS.find((item) => item.key === metric)?.label ?? "PageRank"}</Chip>
        <Chip>虚边 = 摘要相似</Chip>
      </div>

      {expanded && data ? (
        <div
          className="fixed inset-0 z-50 flex flex-col bg-paper"
          role="dialog"
          aria-modal="true"
          aria-label="引用图谱全屏视图"
        >
          <div className="flex h-11 shrink-0 items-center gap-3 border-b border-rule px-5">
            <h3 className="font-serif text-[14px] leading-none text-ink">引用图谱 · 全屏</h3>
            <span className="font-mono text-[10px] text-ink-faint">
              {data.nodes.length} 节点 / {data.edges.length} 边 · {data.metric}
            </span>
            <span className="hidden text-[10px] text-ink-faint sm:inline">
              滚轮缩放 · 拖拽平移 · Esc 退出
            </span>
            <button type="button" className="btn ml-auto px-2 py-[3px] text-[11px]" onClick={() => setExpanded(false)}>
              关闭
            </button>
          </div>

          <div className="flex min-h-0 flex-1 gap-5 overflow-auto px-5 py-4">
            <div className="h-[720px] w-[1200px] shrink-0 rounded border border-rule bg-raised">
              <GraphCanvas
                data={data}
                large
                metric={metric}
                onOpenPaper={openPaper}
                onSelectNode={(node) => {
                  setExpanded(false);
                  setSelected(node);
                }}
                className="h-full w-full"
              />
            </div>

            <aside className="w-[300px] shrink-0 space-y-4">
              <div className="space-y-1.5">
                <p className="label-caps">图谱洞察</p>
                <ul className="space-y-1.5 border-l border-rule-strong pl-2.5">
                  {data.insights.map((insight) => (
                    <li key={insight} className="text-[11px] leading-relaxed text-ink-muted">
                      {insight}
                    </li>
                  ))}
                </ul>
              </div>

              <div className="space-y-1">
                <p className="label-caps">节点 TOP · {data.metric}</p>
                <ol className="divide-y divide-rule border-y border-rule">
                  {[...data.nodes]
                    .sort((a, b) => b.score - a.score)
                    .slice(0, 12)
                    .map((node) => (
                      <li key={node.id}>
                        <button
                          type="button"
                          onClick={() => {
                            if (node.paper_id) {
                              openPaper(node.paper_id);
                            } else {
                              setExpanded(false);
                              setSelected(node);
                            }
                          }}
                          className="flex w-full items-baseline gap-2 py-1.5 text-left"
                          title={node.paper_id ? "点击打开该论文" : "外部参考文献：点击查看指标并交给 Copilot"}
                        >
                          <span
                            className="dot mt-[5px] shrink-0"
                            style={{ backgroundColor: kindColor(node.kind) }}
                            aria-hidden="true"
                          />
                          <span className="min-w-0 flex-1 truncate text-[11.5px] text-ink">{node.label}</span>
                          <span className="shrink-0 font-mono text-[9.5px] text-ink-faint">
                            {node.kind === "seed" ? "seed" : `${node.citations}×`}
                          </span>
                          <span className="shrink-0 font-mono text-[9.5px] text-ink-faint">
                            {node.score.toFixed(3)}
                          </span>
                        </button>
                      </li>
                    ))}
                </ol>
              </div>

              <div className="space-y-1 border-t border-rule pt-3">
                <p className="label-caps">图例</p>
                {KINDS.map((kind) => (
                  <p key={kind} className="flex items-center gap-1.5 text-[11px] text-ink-muted">
                    <span className="dot" style={{ backgroundColor: kindColor(kind) }} aria-hidden="true" />
                    {KIND_LABEL[kind]}
                  </p>
                ))}
                <p className="pt-1 text-[10.5px] leading-relaxed text-ink-faint">
                  颜色越深表示中心性越高（核心 → 次要 → 边缘）；点击带论文的节点（种子 / 库内文献）可跳转到对应论文的阅读工作台。
                </p>
              </div>
            </aside>
          </div>
        </div>
      ) : null}
    </div>
  );
}
