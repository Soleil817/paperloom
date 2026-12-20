"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import {
  describeError,
  getPage,
  pageCropUrl,
  pageImageUrl,
  translate,
  TRANSLATE_LANGUAGES,
  type PageInfo,
  type CitationMention,
  type ReferenceEntry,
  type TranslateLang,
  type TranslatedParagraph,
} from "@/lib/api";
import { bboxToPercent, blockLabel, clamp, truncate } from "@/lib/format";
import { Chip, ErrorNotice, Spinner } from "../ui";

export interface ScrollTarget {
  key: number;
  page: number;
  /** 目标 y 坐标（PDF pt，原点左上） */
  y: number;
}

export interface HighlightTarget {
  page: number;
  bbox: number[];
}

const OVERLAY_TYPES = new Set([
  "heading",
  "paragraph",
  "abstract",
  "formula",
  "table",
  "figure",
  "caption",
  "reference",
  "footer",
]);

const DPI_OPTIONS = [110, 150, 200, 300];

/** 正文里的裸域名（无协议头），需自动补 https:// 才能打开。 */
const BARE_URL_RE =
  /\b(?:www\.)?[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?:com|org|io|ai|net|edu|cn|dev|app|ms)\b(?:\/[^\s<>"')\]]*)?/g;
const EMAIL_RE = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;

/** 图表/表格类命中区后绘制、叠在正文之上。 */
function isVisualBlock(type: string): boolean {
  return type === "figure" || type === "table";
}

/**
 * PDF 阅读区：页面图片 + bbox 覆盖层。
 * bbox 为 PDF 点坐标（原点左上），用 page.width / height 换算成百分比绝对定位，
 * 因此缩放、换 DPI 都不会破坏对齐。
 */
export default function PdfViewer({
  paperId,
  page,
  pageCount,
  highlight,
  scrollTarget,
  citations = [],
  onOpenCitation,
  referenceFor,
  onShowReferencePanel,
  onPageChange,
  onClearHighlight,
}: {
  paperId: string;
  page: number;
  pageCount: number;
  highlight: HighlightTarget | null;
  scrollTarget: ScrollTarget | null;
  /** 当前论文的正文引用锚点（跨页传入，组件内按页过滤） */
  citations?: CitationMention[];
  onOpenCitation?: (mention: CitationMention) => void;
  /** 按引用 key 查参考文献条目，用于点击后就地预览 */
  referenceFor?: (key: string) => ReferenceEntry | null;
  onShowReferencePanel?: (key: string) => void;
  onPageChange: (page: number) => void;
  onClearHighlight: () => void;
}) {
  const [info, setInfo] = useState<PageInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [imgReady, setImgReady] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [dpi, setDpi] = useState(150);
  const [bilingual, setBilingual] = useState(false);
  const [viewMode, setViewMode] = useState<"image" | "text">("image");
  const [draftPage, setDraftPage] = useState(String(page));
  const [hovered, setHovered] = useState<{ type: string; text: string } | null>(null);
  const [citeCard, setCiteCard] = useState<
    { key: string; left: string; top: string; height: string; above: boolean } | null
  >(null);

  const [translations, setTranslations] = useState<Record<string, TranslatedParagraph[]>>({});
  const [translateMeta, setTranslateMeta] = useState<
    Record<string, { mode: string; target: TranslateLang; source: string }>
  >({});
  const [targetLang, setTargetLang] = useState<TranslateLang>("zh");
  const [translating, setTranslating] = useState(false);
  const [translateError, setTranslateError] = useState<string | null>(null);
  const [lens, setLens] = useState<{ id: string; type: string; bbox: number[] } | null>(null);
  const [lensZoom, setLensZoom] = useState(1.6);
  const [lensAxis, setLensAxis] = useState<"y" | "x">("y");
  const [lensPos, setLensPos] = useState<{ x: number; y: number } | null>(null);
  const [lensSize, setLensSize] = useState({ w: 360, h: 250 });

  // 记住上次选择的目标语言（仅浏览器端）
  useEffect(() => {
    const saved = window.localStorage.getItem("paperloom.translateLang");
    if (saved && TRANSLATE_LANGUAGES.some((item) => item.code === saved)) {
      setTargetLang(saved as TranslateLang);
    }
  }, []);

  const primaryRef = useRef<HTMLDivElement | null>(null);
  const translationRef = useRef<HTMLDivElement | null>(null);
  const lensScrollRef = useRef<HTMLDivElement | null>(null);
  const viewerRef = useRef<HTMLDivElement | null>(null);
  const syncingRef = useRef(false);

  useEffect(() => {
    setDraftPage(String(page));
  }, [page]);

  // 页面结构化数据（尺寸 + 文本块 bbox）
  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    setImgReady(false);
    setHovered(null);
    // 换页瞬间清空上一页的 bbox，避免覆盖层短暂错位
    setInfo((prev) => (prev && prev.page === page ? prev : null));
    void (async () => {
      try {
        const data = await getPage(paperId, page);
        if (alive) setInfo(data);
      } catch (err) {
        if (alive) {
          setInfo(null);
          setError(describeError(err));
        }
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, [paperId, page]);

  // 双语：按「语言 + 页」拉取译文（后端按语言落盘缓存，同段不重复计费）
  const translationKey = `${targetLang}:${page}`;
  useEffect(() => {
    if (!bilingual || translations[translationKey]) return;
    let alive = true;
    setTranslating(true);
    setTranslateError(null);
    void (async () => {
      try {
        const result = await translate(paperId, page, page, targetLang);
        if (!alive) return;
        setTranslations((prev) => ({ ...prev, [translationKey]: result.paragraphs }));
        setTranslateMeta((prev) => ({
          ...prev,
          [translationKey]: {
            mode: result.mode,
            target: result.target_lang,
            source: result.source_lang,
          },
        }));
      } catch (err) {
        if (alive) setTranslateError(describeError(err));
      } finally {
        if (alive) setTranslating(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, [bilingual, page, paperId, translationKey, translations, targetLang]);

  // 局部放大镜：Esc 关闭
  useEffect(() => {
    if (!lens) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setLens(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [lens]);

  // 打开新块时回到块首；浮窗内只包含该块自身，不再依赖页面坐标
  useEffect(() => {
    const el = lensScrollRef.current;
    if (!el || !lens) return;
    el.scrollTop = 0;
    el.scrollLeft = 0;
  }, [lens]);

  // 左右模式下把纵向滚轮转成横向滚动（原生监听才能 preventDefault）
  useEffect(() => {
    const el = lensScrollRef.current;
    if (!el || !lens || lensAxis !== "x") return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      el.scrollLeft += event.deltaY;
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [lens, lensAxis]);

  // 翻页后回到页首
  useEffect(() => {
    setLens(null);
    primaryRef.current?.scrollTo({ top: 0 });
    translationRef.current?.scrollTo({ top: 0 });
  }, [page]);


  // 大纲 / 来源跳转：把页面滚动到目标 y
  useEffect(() => {
    if (!scrollTarget || scrollTarget.page !== page || !info || !imgReady) return;
    const container = primaryRef.current;
    if (!container) return;
    const ratio = clamp(scrollTarget.y / info.height, 0, 1);
    const max = Math.max(container.scrollHeight - container.clientHeight, 0);
    const top = clamp(ratio * container.scrollHeight - container.clientHeight * 0.16, 0, max);
    container.scrollTo({ top });
  }, [scrollTarget, page, info, imgReady, bilingual]);

  const commitPage = useCallback(
    (raw: string) => {
      const parsed = Number.parseInt(raw, 10);
      if (!Number.isFinite(parsed)) {
        setDraftPage(String(page));
        return;
      }
      const next = clamp(parsed, 1, Math.max(pageCount, 1));
      setDraftPage(String(next));
      if (next !== page) onPageChange(next);
    },
    [onPageChange, page, pageCount]
  );

  const syncScroll = useCallback((from: HTMLDivElement | null, to: HTMLDivElement | null) => {
    if (!from || !to || syncingRef.current) return;
    const fromMax = from.scrollHeight - from.clientHeight;
    const toMax = to.scrollHeight - to.clientHeight;
    const ratio = fromMax > 0 ? from.scrollTop / fromMax : 0;
    syncingRef.current = true;
    to.scrollTop = ratio * Math.max(toMax, 0);
    window.requestAnimationFrame(() => {
      window.requestAnimationFrame(() => {
        syncingRef.current = false;
      });
    });
  }, []);

  const imageUrl = pageImageUrl(paperId, page, dpi);
  const paragraphs = translations[translationKey] ?? [];
  const meta = translateMeta[translationKey];
  const autoSwitched = Boolean(meta && meta.target !== targetLang);
  // 正文里的 URL / 邮箱 / 裸域名不是文本层链接，这里按块定位生成可点徽标
  const blockLinks = useMemo(() => {
    const rows: { style: { left: string; top: string; height: string }; links: { href: string; label: string }[] }[] = [];
    if (!info) return rows;
    for (const block of info.blocks) {
      if (!["paragraph", "abstract", "caption", "footer"].includes(block.type)) continue;
      const found: { href: string; label: string }[] = [];
      const seen = new Set<string>();
      const add = (href: string, label: string) => {
        if (found.length >= 3 || seen.has(href)) return;
        seen.add(href);
        found.push({ href, label });
      };
      for (const raw of block.text.match(/https?:\/\/[^\s<>"')\]]+/g) ?? []) {
        const url = raw.replace(/[.,;]$/, "");
        add(url, url.replace(/^https?:\/\//, ""));
      }
      for (const mail of block.text.match(EMAIL_RE) ?? []) {
        add(`mailto:${mail}`, mail);
      }
      const covered = found.map((item) => item.href).join(" ");
      for (const bare of block.text.match(BARE_URL_RE) ?? []) {
        if (covered.includes(bare)) continue; // 已被完整 URL 或邮箱覆盖
        add(`https://${bare}`, bare);
      }
      if (found.length === 0) continue;
      const style = bboxToPercent(block.bbox, info.width, info.height);
      if (!style) continue;
      rows.push({ style, links: found });
    }
    return rows;
  }, [info]);
  const activeBox =
    highlight && highlight.page === page && info
      ? bboxToPercent(highlight.bbox, info.width, info.height)
      : null;

  const overlay =
    info && info.width > 0 ? (
      <div className="pointer-events-none absolute inset-0">
        {info.blocks
          .filter(
            (block) =>
              OVERLAY_TYPES.has(block.type) && (block.type === "figure" || block.text.trim().length > 0),
          )
          // 图表/表格后绘制、压在上层：周边正文的 bbox 常与图框重叠，否则点图会命中正文
          .slice()
          .sort((a, b) => Number(isVisualBlock(a.type)) - Number(isVisualBlock(b.type)))
          .map((block) => {
            // 题目+正文、图表+题注在解析阶段已合并为 group_bbox；命中区取两者并集，组框只扩不缩
            const groupBox = Array.isArray(block.meta?.group_bbox) ? (block.meta.group_bbox as number[]) : null;
            const box =
              groupBox && groupBox.length === 4
                ? [
                    Math.min(block.bbox[0], groupBox[0]),
                    Math.min(block.bbox[1], groupBox[1]),
                    Math.max(block.bbox[2], groupBox[2]),
                    Math.max(block.bbox[3], groupBox[3]),
                  ]
                : block.bbox;
            // 段落以非终止符收尾时向下多取一行，避免裁出半句话
            const endsSentence = /[.。!?！？;；:：)"”'’]$/.test((block.text || "").trim());
            const cropBox: [number, number, number, number] =
              !endsSentence && block.type === "paragraph"
                ? [box[0], box[1], box[2], Math.min(box[3] + 13, info.height)]
                : [box[0], box[1], box[2], box[3]];
            const style = bboxToPercent(cropBox, info.width, info.height);
            if (!style) return null;
            return (
              <div
                key={block.id}
                data-type={block.type}
                className="bbox pointer-events-auto cursor-zoom-in"
                style={style}
                onClick={() => {
                  setLens({ id: block.id, type: block.type, bbox: cropBox });
                  setLensAxis("y");
                  setLensPos(null);
                  // 宽扁的整块（图/表/公式/单条文献）按比例定窗，1× 就完整可见；长段正文仍 1.6× 细读
                  const [bx0, by0, bx1, by1] = box;
                  const ratio = (by1 - by0) / Math.max(bx1 - bx0, 1e-6);
                  const visual = isVisualBlock(block.type) || block.type === "formula";
                  if (visual || ratio <= 0.55) {
                    const viewerW = viewerRef.current?.clientWidth ?? 900;
                    const viewerH = viewerRef.current?.clientHeight ?? 700;
                    const width = Math.min(Math.max(viewerW * 0.52, 380), 640);
                    const height = Math.min(width * 0.96 * ratio + 62, viewerH - 48);
                    setLensZoom(1);
                    setLensSize({ w: Math.round(width), h: Math.round(Math.max(height, 220)) });
                  } else {
                    setLensZoom(1.6);
                    setLensSize({ w: 360, h: 250 });
                  }
                }}
                onMouseEnter={() => setHovered({ type: block.type, text: block.text })}
                onMouseLeave={() => setHovered(null)}
              />
            );
          })}
        {activeBox ? (
          <div className="bbox bbox-active pointer-events-none" style={activeBox} />
        ) : null}
        {/* 引用锚点：点击 [12] 直接跳到参考文献条目 */}
        {citations
          .filter((mention) => mention.page === page)
          .map((mention, index) => {
            const style = bboxToPercent(mention.bbox, info.width, info.height);
            if (!style) return null;
            return (
              <button
                key={`${mention.key}-${mention.page}-${index}`}
                type="button"
                className="cite-anchor pointer-events-auto"
                style={style}
                aria-label={`正文引用 [${mention.key}]，查看对应参考文献`}
                onClick={(event) => {
                  event.stopPropagation();
                  onOpenCitation?.(mention);
                  setCiteCard({
                    key: mention.key,
                    left: style.left,
                    top: style.top,
                    height: style.height,
                    above: parseFloat(style.top) > 55,
                  });
                }}
              />
            );
          })}
        {blockLinks.map((row, rowIndex) => (
          <div
            key={`links-${rowIndex}`}
            className="pointer-events-none absolute z-20 flex max-w-[92%] flex-wrap gap-1"
            style={{ left: row.style.left, top: `calc(${row.style.top} + ${row.style.height} + 0.5%)` }}
          >
            {row.links.map((link) => (
              <a
                key={link.href}
                href={link.href}
                target="_blank"
                rel="noreferrer noopener"
                aria-label={`打开 ${link.label}`}
                className="pointer-events-auto max-w-[220px] truncate rounded-sm border border-accent/40 bg-paper/95 px-1.5 py-0.5 font-mono text-[9.5px] text-accent shadow-sm hover:bg-accent hover:text-paper"
                onClick={(event) => event.stopPropagation()}
              >
                {truncate(link.label, 42)}
              </a>
            ))}
          </div>
        ))}
        {citeCard ? (
          <div
            className="pointer-events-auto absolute z-30 w-[300px] max-w-[86%] rounded-sm border border-rule bg-paper p-2.5 text-left shadow-lg"
            style={{
              left: citeCard.left,
              top: citeCard.above ? undefined : `calc(${citeCard.top} + ${citeCard.height} + 1.2%)`,
              bottom: citeCard.above ? `calc(100% - ${citeCard.top} + 1.2%)` : undefined,
            }}
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono text-[10px] text-accent">[{citeCard.key}]</span>
              <button
                type="button"
                onClick={() => setCiteCard(null)}
                className="font-mono text-[10px] text-ink-faint hover:text-ink"
              >
                关闭
              </button>
            </div>
            {(() => {
              const reference = referenceFor?.(citeCard.key) ?? null;
              if (!reference) {
                return <p className="mt-1 text-[12px] leading-snug text-ink-faint">这篇论文的参考文献未解析出该条目。</p>;
              }
              return (
                <>
                  <p className="mt-1 text-[12px] leading-snug text-ink">
                    {truncate(reference.title || reference.raw, 180)}
                  </p>
                  <p className="mt-1 font-mono text-[10px] text-ink-faint">
                    {[reference.authors.slice(0, 3).join(", "), reference.year ? String(reference.year) : ""]
                      .filter(Boolean)
                      .join(" · ") || "作者/年份未识别"}
                    {reference.arxiv_id ? ` · arXiv:${reference.arxiv_id}` : ""}
                  </p>
                </>
              );
            })()}
            <button
              type="button"
              onClick={() => {
                onShowReferencePanel?.(citeCard.key);
                setCiteCard(null);
              }}
              className="mt-2 font-mono text-[10px] text-accent hover:underline"
            >
              在引文面板中查看 →
            </button>
          </div>
        ) : null}
      </div>
    ) : null;

  const pageSurface = (
    <div className="relative" style={{ width: `${zoom * 100}%` }}>
      <img
        key={`${paperId}-${page}-${dpi}`}
        src={imageUrl}
        alt={`第 ${page} 页`}
        draggable={false}
        onLoad={() => setImgReady(true)}
        onError={() => setError(`第 ${page} 页渲染失败（后端可能未提供该页图像）`)}
        onClick={() => setLens(null)}
        className="sheet block w-full"
      />
      {overlay}
    </div>
  );

  // 文本模式：把解析出的语义块按阅读顺序排成网页文本，支持原生选中与复制
  const renderInline = (text: string) => {
    const parts = text.split(
      /(\[[A-Za-z0-9+]{1,20}(?:\s*[,，;；]\s*[A-Za-z0-9+]{1,20})*\]|https?:\/\/[^\s<>"')\]]+|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})/g
    );
    return parts.map((part, index) => {
      const cite = /^\[([^\]]+)\]$/.exec(part);
      if (cite) {
        const keys = cite[1]
          .split(/[,，;；]/)
          .map((item) => item.trim())
          .filter(Boolean)
          .filter((key) => referenceFor?.(key));
        if (keys.length > 0) {
          return (
            <span key={index} className="whitespace-nowrap">
              [
              {keys.map((key, i) => (
                <span key={`${key}-${i}`}>
                  {i > 0 ? ", " : ""}
                  <button
                    type="button"
                    onClick={() => onShowReferencePanel?.(key)}
                    className="cursor-pointer border-b border-dashed border-accent-line text-accent hover:bg-accent-wash"
                  >
                    {key}
                  </button>
                </span>
              ))}
              ]
            </span>
          );
        }
      }
      if (/^https?:\/\//.test(part)) {
        return (
          <a
            key={index}
            href={part}
            target="_blank"
            rel="noreferrer noopener"
            className="break-all text-accent underline decoration-dotted"
          >
            {part}
          </a>
        );
      }
      if (/^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/.test(part)) {
        return (
          <a key={index} href={`mailto:${part}`} className="break-all text-accent underline decoration-dotted">
            {part}
          </a>
        );
      }
      return <span key={index}>{part}</span>;
    });
  };

  const textSurface = info ? (
    <div className="mx-auto w-full max-w-[720px] rounded-sm border border-rule bg-white px-7 py-7 text-ink shadow-sm">
      <div className="mb-4 flex items-center justify-between gap-2 border-b border-rule pb-2">
        <span className="font-mono text-[10px] text-ink-faint">
          第 {page} 页 · 文本模式（可直接拖选 / Ctrl+A / Ctrl+C）
        </span>
        <span className="font-mono text-[10px] text-ink-faint">{info.blocks.length} blocks</span>
      </div>
      {info.blocks.every((block) => !(block.text || "").trim()) ? (
        <p className="py-6 text-center text-[12px] text-ink-faint">本页没有文本层（可能是扫描件），请切回「原图」查看。</p>
      ) : (
        <div className="text-[13.5px] leading-7">
          {info.blocks.map((block) => {
            const text = (block.text || "").trim();
            if (!text) return null;
            if (block.type === "heading") {
              const level = block.level ?? 2;
              const style =
                level <= 1
                  ? "mt-5 mb-2 font-serif text-[17px] font-semibold"
                  : level === 2
                    ? "mt-4 mb-1.5 font-serif text-[15px] font-semibold"
                    : "mt-3 mb-1 font-serif text-[13.5px] font-semibold";
              return (
                <h3 key={block.id} className={style}>
                  {renderInline(text)}
                </h3>
              );
            }
            if (block.type === "figure") {
              return (
                <p key={block.id} className="my-2 rounded border border-dashed border-rule px-2 py-1.5 text-[11px] text-ink-faint">
                  图表区域，切回「原图」查看
                </p>
              );
            }
            if (block.type === "table") {
              return (
                <pre
                  key={block.id}
                  className="my-2 overflow-x-auto whitespace-pre-wrap rounded bg-raised px-3 py-2 font-mono text-[11.5px] leading-6 text-ink-muted"
                >
                  {text}
                </pre>
              );
            }
            if (block.type === "formula") {
              return (
                <div key={block.id} className="my-2 overflow-x-auto text-center font-mono text-[12px] text-ink-muted">
                  {text}
                </div>
              );
            }
            if (block.type === "caption") {
              return (
                <p key={block.id} className="my-1.5 text-[12px] italic leading-6 text-ink-muted">
                  {renderInline(text)}
                </p>
              );
            }
            if (block.type === "reference" || block.type === "page_number" || block.type === "footer") {
              return (
                <p key={block.id} className="my-1 text-[11px] leading-6 text-ink-faint">
                  {renderInline(text)}
                </p>
              );
            }
            return (
              <p key={block.id} className="mb-3 text-justify">
                {renderInline(text)}
              </p>
            );
          })}
        </div>
      )}
    </div>
  ) : null;

  // 浮窗几何：只按宽度缩放，高度交给图片原始比例，避免字体被拉伸
  const lensBox = lens ? (() => {
    const lensW = lensSize.w;
    const lensH = lensSize.h;
    const imgW = lensW * 0.96 * lensZoom;
    return { lensW, lensH, imgW };
  })() : null;

  // 拖动标题栏移动浮窗，限制在阅读区内
  const startLensDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    const root = viewerRef.current;
    const win = event.currentTarget.parentElement;
    if (!root || !win) return;
    event.preventDefault();
    const rootRect = root.getBoundingClientRect();
    const winRect = win.getBoundingClientRect();
    const offsetX = event.clientX - winRect.left;
    const offsetY = event.clientY - winRect.top;
    setLensPos({ x: winRect.left - rootRect.left, y: winRect.top - rootRect.top });
    const onMove = (moveEvent: PointerEvent) => {
      setLensPos({
        x: clamp(moveEvent.clientX - offsetX - rootRect.left, 0, rootRect.width - winRect.width),
        y: clamp(moveEvent.clientY - offsetY - rootRect.top, 0, rootRect.height - winRect.height),
      });
    };
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  // 拖动右下角调整浮窗大小
  const startLensResize = (event: ReactPointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    const startX = event.clientX;
    const startY = event.clientY;
    const startW = lensSize.w;
    const startH = lensSize.h;
    const rootRect = viewerRef.current?.getBoundingClientRect();
    const maxW = rootRect ? Math.max(280, rootRect.width - 24) : 1200;
    const maxH = rootRect ? Math.max(200, rootRect.height - 80) : 900;
    const onMove = (moveEvent: PointerEvent) => {
      setLensSize({
        w: clamp(startW + moveEvent.clientX - startX, 260, maxW),
        h: clamp(startH + moveEvent.clientY - startY, 180, maxH),
      });
    };
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  return (
    <div ref={viewerRef} className="relative flex min-h-0 flex-1 flex-col bg-sunken">
      {/* ---------------------------------------------------------- 工具条 */}
      <div className="flex h-10 shrink-0 items-center gap-3 border-b border-rule bg-raised px-4">
        <div className="flex items-center gap-1">
          <button
            type="button"
            className="icon-btn"
            onClick={() => onPageChange(clamp(page - 1, 1, pageCount))}
            disabled={page <= 1}
            title="上一页"
          >
            ‹
          </button>
          <input
            value={draftPage}
            onChange={(event) => setDraftPage(event.target.value)}
            onBlur={(event) => commitPage(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") commitPage(draftPage);
              if (event.key === "Escape") setDraftPage(String(page));
            }}
            inputMode="numeric"
            aria-label="页码"
            className="w-9 border-0 border-b border-rule bg-transparent py-0.5 text-center font-mono text-[11.5px] outline-none focus:border-accent"
          />
          <span className="font-mono text-[10.5px] text-ink-faint">/ {pageCount}</span>
          <button
            type="button"
            className="icon-btn"
            onClick={() => onPageChange(clamp(page + 1, 1, pageCount))}
            disabled={page >= pageCount}
            title="下一页"
          >
            ›
          </button>
        </div>

        <span className="h-4 w-px bg-rule" aria-hidden="true" />

        <div className="flex items-center gap-1">
          <button
            type="button"
            className="icon-btn"
            onClick={() => setZoom((value) => clamp(Number((value - 0.1).toFixed(2)), 0.8, 2))}
            disabled={zoom <= 0.8}
            title="缩小"
          >
            −
          </button>
          <span className="w-10 text-center font-mono text-[10.5px] text-ink-muted">
            {Math.round(zoom * 100)}%
          </span>
          <button
            type="button"
            className="icon-btn"
            onClick={() => setZoom((value) => clamp(Number((value + 0.1).toFixed(2)), 0.8, 2))}
            disabled={zoom >= 2}
            title="放大"
          >
            +
          </button>
        </div>

        <span className="h-4 w-px bg-rule" aria-hidden="true" />

        <label className="flex items-center gap-1.5">
          <span className="label-caps">DPI</span>
          <select
            value={dpi}
            onChange={(event) => setDpi(Number(event.target.value))}
            className="cursor-pointer border border-rule bg-raised px-1 py-0.5 font-mono text-[10.5px] text-ink-muted outline-none"
          >
            {DPI_OPTIONS.map((option) => (
              <option key={option} value={option}>
                {option}
              </option>
            ))}
          </select>
        </label>

        <button
          type="button"
          className={"btn " + (bilingual ? "btn-primary" : "")}
          onClick={() => setBilingual((value) => !value)}
          disabled={!bilingual && (!info || info.blocks.length === 0)}
          title={
            !info || info.blocks.length === 0
              ? "本页没有可抽取文本层（扫描件），无法生成对照译文"
              : "并排展示原文与目标语言译文，滚动比例联动"
          }
        >
          双语对照
        </button>

        <div className="flex items-center overflow-hidden rounded border border-rule">
          {(["image", "text"] as const).map((mode) => (
            <button
              key={mode}
              type="button"
              onClick={() => setViewMode(mode)}
              className={
                "px-2 py-0.5 font-mono text-[10.5px] transition-colors " +
                (viewMode === mode ? "bg-accent text-paper" : "bg-raised text-ink-muted hover:text-ink")
              }
            >
              {mode === "image" ? "原图" : "文本"}
            </button>
          ))}
        </div>

        <div className="ml-auto flex items-center gap-1.5">
          {info?.two_column ? <Chip>双栏</Chip> : null}
          {info?.scanned ? <Chip tone="warn">扫描件</Chip> : null}
          {info ? <Chip title="本页解析出的文本块数量">{info.blocks.length} blocks</Chip> : null}
          {loading ? <Chip>载入</Chip> : null}
        </div>
      </div>

      {error ? (
        <div className="px-4 py-2">
          <ErrorNotice compact message={error} />
        </div>
      ) : null}

      {/* ---------------------------------------------------------- 阅读区 */}
      <div className="flex min-h-0 flex-1">
        <div
          ref={primaryRef}
          onScroll={() => {
            if (!bilingual) return;
            syncScroll(primaryRef.current, translationRef.current);
          }}
          className="min-w-0 flex-1 overflow-auto px-5 py-4"
        >
          {loading && !info ? (
            <div className="flex h-full items-center justify-center">
              <Spinner label="渲染页面" />
            </div>
          ) : viewMode === "text" ? (
            textSurface
          ) : (
            <div className="flex justify-center">{pageSurface}</div>
          )}
        </div>

        {bilingual ? (
          <div
            ref={translationRef}
            onScroll={() => syncScroll(translationRef.current, primaryRef.current)}
            className="flex w-[44%] min-w-[300px] flex-col overflow-auto border-l border-rule bg-raised px-4 py-4"
          >
            <div className="mb-2 flex items-center justify-between gap-2 border-b border-rule pb-1.5">
              <span className="label-caps">译文 · 第 {page} 页</span>
              <div className="flex items-center gap-1">
                <select
                  value={targetLang}
                  onChange={(event) => {
                    const next = event.target.value as TranslateLang;
                    setTargetLang(next);
                    window.localStorage.setItem("paperloom.translateLang", next);
                  }}
                  className="cursor-pointer border border-rule bg-raised px-1 py-0.5 font-mono text-[10px] text-ink-muted outline-none transition-colors hover:border-rule-strong focus:border-accent"
                  title="目标语言：原文语言自动识别；选到与原文相同的语言时自动切换为对译语言"
                >
                  {TRANSLATE_LANGUAGES.map((item) => (
                    <option key={item.code} value={item.code}>
                      {item.label}
                    </option>
                  ))}
                </select>
                {meta ? <Chip tone={meta.mode === "live" ? "ok" : "warn"}>{meta.mode}</Chip> : null}
                <Chip>{paragraphs.length} 段</Chip>
              </div>
            </div>

            {autoSwitched && meta ? (
              <p className="mb-2 border-l border-rule-strong pl-2 text-[10.5px] leading-relaxed text-ink-faint">
                原文已是
                {TRANSLATE_LANGUAGES.find((item) => item.code === meta.source)?.label ?? meta.source}
                ，已自动译为
                {TRANSLATE_LANGUAGES.find((item) => item.code === meta.target)?.label ?? meta.target}。
              </p>
            ) : null}

            {translateError ? <ErrorNotice compact message={translateError} /> : null}
            {translating && paragraphs.length === 0 ? <Spinner label="翻译本页段落" /> : null}
            {meta?.mode === "mock" && paragraphs.length > 0 ? (
              <p className="mb-2 border-l border-rule-strong pl-2 text-[10.5px] leading-relaxed text-ink-faint">
                当前为离线演示译文：配置 LLM_API_KEY 后，同一接口会输出真实译文，段落 bbox 对齐关系不变。
              </p>
            ) : null}
            {!translating && paragraphs.length === 0 && !translateError ? (
              info?.scanned ? (
                <div className="border-l-2 bg-sunken px-2.5 py-2" style={{ borderColor: "var(--warn-line)" }}>
                  <p className="text-[11.5px] leading-relaxed text-ink-muted">
                    该 PDF 没有文本层：这一页是扫描图像（虽然看起来像文字，但无法选中或抽取），因此不能生成段落级译文。
                  </p>
                  <p className="mt-1 text-[10.5px] leading-relaxed text-ink-faint">
                    页面图像仍可正常阅读与引用；在环境中安装 Tesseract OCR 后重新解析该论文，即可获得文本块、检索与对照译文。
                  </p>
                </div>
              ) : (
                <p className="py-2 text-[11.5px] text-ink-faint">本页没有可翻译的正文段落。</p>
              )
            ) : null}

            <div className="space-y-2.5">
              {paragraphs.map((paragraph) => (
                <article key={paragraph.block_id} className="border-b border-rule pb-2 last:border-b-0">
                  <p className="text-[12.5px] leading-relaxed text-ink">{paragraph.dst}</p>
                  <p className="mt-1 text-[10.5px] leading-relaxed text-ink-faint">{paragraph.src}</p>
                  <div className="mt-1 flex items-center gap-1">
                    <span className="font-mono text-[9px] text-ink-faint">{paragraph.block_id.slice(0, 12)}</span>
                    {paragraph.cached ? <Chip title="命中翻译缓存，未重复调用模型">cached</Chip> : null}
                  </div>
                </article>
              ))}
            </div>
          </div>
        ) : null}
      </div>

      {/* ------------------------------------------------------- 原文浮窗 */}
      {lens && lensBox ? (
        <div
          className="absolute z-20 overflow-hidden rounded border border-rule-strong bg-raised"
          style={{
            width: lensBox.lensW,
            boxShadow: "var(--sheet-shadow)",
            ...(lensPos ? { left: lensPos.x, top: lensPos.y } : { right: 16, bottom: 36 }),
          }}
        >
          <div
            onPointerDown={startLensDrag}
            className="flex h-8 cursor-grab touch-none select-none items-center justify-between gap-2 border-b border-rule px-2 active:cursor-grabbing"
            title="按住标题栏拖动浮窗"
          >
            <span className="label-caps truncate">
              <span className="mr-1 text-ink-faint">⠿</span>原文浮窗 · {blockLabel(lens.type)}
            </span>
            <div className="flex shrink-0 items-center gap-1">
              <button
                type="button"
                className="icon-btn"
                onPointerDown={(event) => event.stopPropagation()}
                onClick={() => setLensZoom((value) => clamp(Number((value - 0.25).toFixed(2)), 1, 5))}
                disabled={lensZoom <= 1}
                title="缩小（文字更小、视野更大）"
              >
                −
              </button>
              <span className="w-9 text-center font-mono text-[10px] text-ink-muted">
                {lensZoom.toFixed(2)}×
              </span>
              <button
                type="button"
                className="icon-btn"
                onPointerDown={(event) => event.stopPropagation()}
                onClick={() => setLensZoom((value) => clamp(Number((value + 0.25).toFixed(2)), 1, 5))}
                disabled={lensZoom >= 5}
                title="放大（文字更大，最高 5×）"
              >
                +
              </button>
              <button
                type="button"
                className="icon-btn"
                onPointerDown={(event) => event.stopPropagation()}
                onClick={() => setLens(null)}
                title="关闭（Esc）"
              >
                ×
              </button>
            </div>
          </div>
          <div
            ref={lensScrollRef}
            onDoubleClick={() => setLensAxis((value) => (value === "y" ? "x" : "y"))}
            className="relative cursor-default overflow-auto bg-white"
            style={{
              width: lensBox.lensW,
              height: lensBox.lensH,
              overscrollBehavior: "contain",
            }}
            title={lensAxis === "y" ? "滚轮上下滚动；双击切换为左右" : "滚轮左右滚动；双击切换为上下"}
          >
            <div className="relative" style={{ width: lensBox.imgW }}>
              <img
                src={pageCropUrl(paperId, page, lens.bbox)}
                alt="原文浮窗预览"
                draggable={false}
                className="block h-auto max-w-none select-none"
                style={{ width: lensBox.imgW }}
              />
              {/* 浮窗里也叠一层引用锚点：按裁剪框换算位置，点一下同样弹出文献卡片 */}
              {citations
                .filter((mention) => mention.page === page && mention.bbox.length >= 4)
                .filter((mention) => {
                  const [x0, y0, x1, y1] = mention.bbox;
                  const [cx0, cy0, cx1, cy1] = lens.bbox;
                  return x1 > cx0 && x0 < cx1 && y1 > cy0 && y0 < cy1;
                })
                .map((mention, index) => {
                  const [cx0, cy0, cx1, cy1] = lens.bbox;
                  const cropW = Math.max(cx1 - cx0, 1e-6);
                  const cropH = Math.max(cy1 - cy0, 1e-6);
                  const [x0, y0, x1, y1] = mention.bbox;
                  return (
                    <button
                      key={`lens-${mention.key}-${mention.page}-${index}`}
                      type="button"
                      className="cite-anchor pointer-events-auto"
                      style={{
                        left: `${((x0 - cx0) / cropW) * 100}%`,
                        top: `${((y0 - cy0) / cropH) * 100}%`,
                        width: `${((x1 - x0) / cropW) * 100}%`,
                        height: `${((y1 - y0) / cropH) * 100}%`,
                      }}
                      aria-label={`浮窗引用 [${mention.key}]，查看对应参考文献`}
                      onClick={(event) => {
                        event.stopPropagation();
                        onOpenCitation?.(mention);
                        const style = info ? bboxToPercent(mention.bbox, info.width, info.height) : null;
                        if (style) {
                          setCiteCard({
                            key: mention.key,
                            left: style.left,
                            top: style.top,
                            height: style.height,
                            above: parseFloat(style.top) > 55,
                          });
                        }
                        setLens(null);
                      }}
                    />
                  );
                })}
            </div>
          </div>
          <div className="flex items-center justify-between border-t border-rule py-1 pl-2 pr-4">
            <span className="text-[10px] text-ink-faint">
              滚轮{lensAxis === "y" ? "上下" : "左右"} · 双击换向 · 拖标题移动
            </span>
            <span className="font-mono text-[9.5px] text-ink-faint">p.{page} · 1200DPI</span>
          </div>
          <div
            onPointerDown={startLensResize}
            className="absolute bottom-0 right-0 h-4 w-4 cursor-nwse-resize text-ink-faint"
            title="拖动改变浮窗大小"
            aria-hidden
          >
            <svg viewBox="0 0 16 16" className="h-full w-full">
              <path d="M15 6L6 15M15 11L11 15" stroke="currentColor" strokeWidth="1.4" fill="none" />
            </svg>
          </div>
        </div>
      ) : null}

      {/* ---------------------------------------------------------- 状态条 */}
      <div className="flex h-7 shrink-0 items-center gap-2 border-t border-rule bg-raised px-4">
        {hovered ? (
          <>
            <Chip tone="accent">{blockLabel(hovered.type)}</Chip>
            <span className="min-w-0 flex-1 truncate text-[10.5px] text-ink-muted">
              {hovered.text
                ? truncate(hovered.text.replace(/\s+/g, " "), 220)
                : "点击提取整幅图表（1200DPI）"}
            </span>
          </>
        ) : (
          <span className="text-[10.5px] text-ink-faint">
            悬停仅在底部显示解析块类型；单击正文块打开原文浮窗（1200DPI，最高 5×），单击空白处不弹浮窗：滚轮上下滚动，双击换向，拖标题移窗、拖右下角改大小，Esc 关闭。
          </span>
        )}
        {highlight && highlight.page === page ? (
          <button
            type="button"
            className="btn btn-quiet ml-auto px-1.5 py-0 font-mono text-[9.5px]"
            onClick={onClearHighlight}
          >
            清除高亮
          </button>
        ) : null}
      </div>
    </div>
  );
}
