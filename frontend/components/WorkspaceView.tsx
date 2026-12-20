"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  API_BASE,
  deletePaper,
  describeError,
  importLocal,
  listPapers,
  type PaperMeta,
} from "@/lib/api";
import AppHeader from "./AppHeader";
import PaperCard from "./PaperCard";
import UploadDropzone from "./UploadDropzone";
import OnlineSearchCard from "./OnlineSearchCard";
import { Chip, EmptyState, ErrorNotice, LoadingBlock, SectionLabel, StatusDot } from "./ui";

/** 工作台：左侧入库，右侧资料库目录。 */
export default function WorkspaceView() {
  const [papers, setPapers] = useState<PaperMeta[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [healthToken, setHealthToken] = useState(0);
  const [importing, setImporting] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await listPapers();
      setPapers(data);
      setError(null);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const stats = useMemo(() => {
    const pages = papers.reduce((sum, item) => sum + item.page_count, 0);
    const chunks = papers.reduce((sum, item) => sum + item.chunk_count, 0);
    const refs = papers.reduce((sum, item) => sum + item.reference_count, 0);
    const scanned = papers.filter((item) => item.scanned).length;
    return { pages, chunks, refs, scanned };
  }, [papers]);

  const handleUploaded = useCallback((paper: PaperMeta) => {
    setPapers((prev) => {
      const exists = prev.some((item) => item.paper_id === paper.paper_id);
      return exists ? prev.map((item) => (item.paper_id === paper.paper_id ? paper : item)) : [paper, ...prev];
    });
    setNotice(`已解析入库：《${paper.title || paper.paper_id}》`);
    setHealthToken((value) => value + 1);
  }, []);

  const handleImportLocal = useCallback(async () => {
    setImporting(true);
    setNotice(null);
    try {
      const data = await importLocal();
      setPapers(data);
      setError(null);
      setNotice(`已导入 pdf/ 目录测试用例：${data.length} 篇`);
    } catch (err) {
      setError(describeError(err));
    } finally {
      setImporting(false);
      setHealthToken((value) => value + 1);
    }
  }, []);

  const handleDelete = useCallback(
    async (paperId: string) => {
      setDeleting(paperId);
      try {
        await deletePaper(paperId);
        setPapers((prev) => prev.filter((item) => item.paper_id !== paperId));
        setNotice("已从资料库移除该论文。");
        setHealthToken((value) => value + 1);
      } catch (err) {
        setError(describeError(err));
      } finally {
        setDeleting(null);
      }
    },
    []
  );

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-paper">
      <AppHeader refreshToken={healthToken} />

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-[1180px] px-6">
          {/* ------------------------------------------------- 刊头：定位与规模 */}
          <header className="flex flex-col gap-6 border-b border-rule pb-7 pt-9 lg:flex-row lg:items-end lg:justify-between">
            <div className="max-w-[54ch]">
              <p className="label-caps">PaperLoom · 科研文献工作台</p>
              <h1 className="mt-3 font-serif text-[26px] leading-[1.4] tracking-[-0.02em] text-ink">
                把论文变成可检索、可追溯、可复核的证据
              </h1>
              <p className="mt-2.5 text-[12.5px] leading-[1.8] text-ink-muted">
                版面级解析 PDF，混合检索后逐句标注{" "}
                <span className="font-mono text-[11.5px] text-accent">[S#]</span>{" "}
                出处；点击引用即可回到原文页码与坐标，没有证据的问题直接拒答。
              </p>
            </div>

            <div className="flex shrink-0 items-end gap-8 lg:pb-1">
              <Metric label="论文" value={papers.length} unit="篇" />
              <span className="mb-1 h-8 w-px bg-rule" aria-hidden="true" />
              <Metric label="总页数" value={stats.pages} unit="页" />
              <span className="mb-1 h-8 w-px bg-rule" aria-hidden="true" />
              <Metric label="参考文献" value={stats.refs} unit="条" />
            </div>
          </header>

          <div className="grid grid-cols-1 gap-x-12 gap-y-8 py-8 lg:grid-cols-[304px_minmax(0,1fr)]">
            {/* ------------------------------------------------------- 左：入库 */}
            <aside className="space-y-6 lg:sticky lg:top-8 lg:self-start">
              <div className="space-y-3">
                <SectionLabel extra="01">文献入库</SectionLabel>
                <UploadDropzone onUploaded={handleUploaded} />
                <button
                  type="button"
                  className="btn w-full"
                  onClick={() => void handleImportLocal()}
                  disabled={importing}
                >
                  {importing ? "导入中…" : "一键导入 pdf/ 目录示例论文"}
                </button>
                <p className="text-[11px] leading-relaxed text-ink-faint">
                  导入接口为幂等操作：已解析的 PDF 不会重复入库。中英对照、图谱与去重均基于已入库论文实时计算。
                </p>
              </div>

            <div className="space-y-1.5 border-t border-rule pt-4">
              <SectionLabel extra="02">在线检索</SectionLabel>
              <p className="text-[11px] leading-relaxed text-ink-faint">
                arXiv 官方接口检索，预览题录后一键下载全文并入库。
              </p>
              <OnlineSearchCard onImported={handleUploaded} />
            </div>

            <div className="space-y-1.5 border-t border-rule pt-4 text-[11px] leading-relaxed text-ink-faint">
              <p className="label-caps pb-1">能力范围</p>
              <p>· 多模态版面解析：双栏重建、公式/表格/图注识别、扫描件 OCR</p>
              <p>· 混合检索：Dense + BM25 + RRF 融合，回答逐句溯源到页码与 bbox</p>
              <p>· 引用图谱：PageRank 基石文献、共被引交叉点、介数桥接文献</p>
              <p>· 版本去重、Future Work 聚类与表格转 TikZ</p>
            </div>
          </aside>

          {/* ------------------------------------------------------- 右：论文库 */}
          <section className="min-w-0">
            <div className="flex items-baseline justify-between gap-4 border-b border-rule pb-3">
              <div className="flex items-baseline gap-3">
                <h2 className="font-serif text-[19px] leading-none text-ink">论文库</h2>
                <span className="font-mono text-[10.5px] text-ink-faint">
                  {papers.length} 篇 · 点击进入阅读工作台
                </span>
              </div>
              <button type="button" className="btn btn-quiet" onClick={() => void load()} disabled={loading}>
                刷新
              </button>
            </div>

            {notice ? (
              <p className="mt-2 flex items-center gap-1.5 text-[11.5px] text-ok">
                <StatusDot tone="ok" />
                {notice}
              </p>
            ) : null}

            {error ? (
              <div className="mt-3">
                <ErrorNotice message={error} onRetry={() => void load()} />
              </div>
            ) : null}

            <div className="mt-3">
              {loading && papers.length === 0 ? (
                <LoadingBlock label="读取论文索引" />
              ) : papers.length === 0 ? (
                <div className="py-6">
                  <EmptyState
                    title="资料库为空"
                    hint="上传一篇 PDF，或一键导入 pdf/ 目录下的赛题测试用例，即可开始解析、检索与溯源问答。"
                    action={
                      <button
                        type="button"
                        className="btn btn-primary"
                        onClick={() => void handleImportLocal()}
                        disabled={importing}
                      >
                        {importing ? "导入中…" : "导入示例论文"}
                      </button>
                    }
                  />
                </div>
              ) : (
                papers.map((paper, index) => (
                  <PaperCard
                    key={paper.paper_id}
                    paper={paper}
                    index={index}
                    onDelete={(id) => void handleDelete(id)}
                    deleting={deleting === paper.paper_id}
                  />
                ))
              )}
            </div>

            <div className="mt-6 flex flex-wrap items-center gap-2 border-t border-rule pt-3">
              <Chip title="浏览器侧直连的后端地址，可通过 NEXT_PUBLIC_API_BASE 覆盖">{`API ${API_BASE}`}</Chip>
              <Chip title="前端为独立部署单元，仅通过 REST + SSE 与后端通信">前后端解耦</Chip>
              <Chip title="Next.js App Router + TypeScript + Tailwind">Next.js 15</Chip>
            </div>
            </section>
          </div>
        </div>
      </div>
    </div>
  );
}

/** 刊头条目：衬线大号数字 + 小型大写标签，承担「资料库规模」的视觉锚点。 */
function Metric({ label, value, unit }: { label: string; value: number; unit?: string }) {
  return (
    <div className="text-right">
      <p className="font-serif text-[26px] leading-none text-ink">
        {value}
        {unit ? <span className="ml-1 font-sans text-[10.5px] text-ink-faint">{unit}</span> : null}
      </p>
      <p className="mt-2 font-mono text-[9.5px] uppercase tracking-[0.16em] text-ink-faint">{label}</p>
    </div>
  );
}
