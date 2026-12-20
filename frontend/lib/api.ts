/**
 * PaperLoom 后端 API 客户端。
 *
 * 字段语义与 backend/app/schemas.py 逐字段对齐；
 * 所有网络错误统一转换为 ApiError / NetworkError，便于 UI 展示明确提示。
 */

import { consumeSSE } from "./sse";

const RAW_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

export const API_BASE = RAW_BASE.replace(/\/+$/, "");

// ----------------------------------------------------------------- 数据类型
export type BlockType =
  | "heading"
  | "paragraph"
  | "abstract"
  | "formula"
  | "table"
  | "figure"
  | "caption"
  | "reference"
  | "page_number"
  | "footer";

export interface Health {
  status: string;
  version: string;
  llm_mode: "live" | "mock" | string;
  llm_model: string;
  embedding_mode: string;
  papers: number;
}

export interface OutlineNode {
  id: string;
  title: string;
  level: number;
  page: number;
  block_id: string;
  y: number;
}

export interface PaperMeta {
  paper_id: string;
  title: string;
  authors: string[];
  year: number | null;
  arxiv_id: string | null;
  abstract: string;
  page_count: number;
  scanned: boolean;
  ocr?: boolean;
  two_column: boolean;
  outline: OutlineNode[];
  created_at: string;
  size_bytes: number;
  chunk_count: number;
  reference_count: number;
  file_url: string;
  warnings: string[];
}

export interface Block {
  id: string;
  type: BlockType;
  page: number;
  text: string;
  bbox: number[];
  level: number | null;
  column: number | null;
  font_size: number | null;
  meta: Record<string, unknown>;
}

export interface PageInfo {
  page: number;
  width: number;
  height: number;
  two_column: boolean;
  scanned: boolean;
  blocks: Block[];
}

export interface ReferenceEntry {
  key: string;
  index: number | null;
  raw: string;
  title: string | null;
  authors: string[];
  year: number | null;
  arxiv_id: string | null;
}

export interface CitationMention {
  key: string;
  page: number;
  bbox: number[];
  text: string;
}

export interface ReferencesResponse {
  references: ReferenceEntry[];
  mentions: CitationMention[];
}

export interface Source {
  chunk_id: string;
  paper_id: string;
  paper_title: string;
  page: number;
  page_end: number;
  bbox: number[];
  quote: string;
  score: number;
  retriever: "dense" | "sparse" | "hybrid" | "rerank" | string;
  heading_path: string[];
}

export interface TranslatedParagraph {
  block_id: string;
  page: number;
  bbox: number[];
  src: string;
  dst: string;
  cached: boolean;
}

export interface TranslateResponse {
  paragraphs: TranslatedParagraph[];
  mode: "live" | "mock" | string;
  target_lang: TranslateLang;
  source_lang: string;
}

/** 支持互译的语言：原文语言自动识别，目标语言可任选。 */
export const TRANSLATE_LANGUAGES = [
  { code: "zh", label: "中文" },
  { code: "en", label: "English" },
  { code: "ja", label: "日本語" },
  { code: "ko", label: "한국어" },
  { code: "th", label: "ไทย" },
  { code: "yue", label: "粤语" },
  { code: "it", label: "Italiano" },
] as const;

export type TranslateLang = (typeof TRANSLATE_LANGUAGES)[number]["code"];

export interface GraphNode {
  id: string;
  label: string;
  kind: "seed" | "reference" | "external";
  score: number;
  betweenness: number;
  citations: number;
  year: number | null;
  paper_id: string | null;
  role: string;
}

export interface GraphEdge {
  source: string;
  target: string;
  kind: "cites" | "similar";
  weight: number;
}

export interface GraphResponse {
  nodes: GraphNode[];
  edges: GraphEdge[];
  metric: string;
  seeds: string[];
  insights: string[];
}

export interface DuplicateMember {
  paper_id: string;
  title: string;
  similarity: number;
  page_count: number;
  year: number | null;
  arxiv_id: string | null;
  diff_summary: string[];
}

export interface DedupGroup {
  canonical: DuplicateMember;
  duplicates: DuplicateMember[];
  reason: string;
}

export interface DedupResponse {
  groups: DedupGroup[];
  scanned: number;
}

export interface FutureWorkItem {
  text: string;
  paper_id: string;
  paper_title: string;
  page: number;
  quote: string;
  cluster: string;
  dedup_key: string;
  merged_from: string[];
}

export interface FutureWorkResponse {
  items: FutureWorkItem[];
  clusters: Record<string, string[]>;
}

export interface VisualizeResponse {
  target: string;
  content: string;
  source_table: string;
}

export interface Guardrails {
  unknown_citations?: string[];
  coverage?: number;
  structured?: boolean;
  warnings?: string[];
}

export type ClaimStatus = "supported" | "weak" | "unsupported" | "contradicted";

export interface ClaimCheck {
  id: number;
  claim: string;
  status: ClaimStatus;
  score: number;
  source_index: number | null;
  page: number | null;
  paper_title: string | null;
  evidence: string;
  reason: string;
  cited: number[];
}

export interface VerifySummary {
  total: number;
  supported: number;
  weak: number;
  unsupported: number;
  contradicted: number;
}

export interface VerifyResponse {
  claims: ClaimCheck[];
  summary: VerifySummary;
  mode: "llm" | "lexical" | string;
}

export interface Artifact {
  kind: "mermaid" | "tikz" | "graph" | string;
  content: string;
}

export interface ChatHistoryMessage {
  role: "user" | "assistant";
  content: string;
}

export interface ChatRequest {
  question: string;
  paper_ids: string[];
  history: ChatHistoryMessage[];
  mode: "agent" | "rag";
  top_k: number;
}

export interface PlanStepPayload {
  id: string;
  title: string;
  tool: string | null;
  status: string;
}

export interface ChatPlanEvent {
  planner: "llm" | "rule" | string;
  steps: PlanStepPayload[];
}

export interface ChatStepEvent {
  id: string;
  status: "running" | "done" | "skipped" | "error" | string;
  detail: string;
}

export interface ChatFinalEvent {
  answer: string;
  guardrails: Guardrails;
  artifacts: Artifact[];
  insights: string[];
  sources_count: number;
  latency_ms: number;
  answer_preview?: string;
}

export interface ChatHandlers {
  onPlan?: (payload: ChatPlanEvent) => void;
  onStep?: (payload: ChatStepEvent) => void;
  onArtifact?: (payload: Artifact) => void;
  onSources?: (payload: Source[]) => void;
  onToken?: (text: string) => void;
  onFinal?: (payload: ChatFinalEvent) => void;
  onError?: (message: string) => void;
}

// ----------------------------------------------------------------- 错误类型
export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

export class NetworkError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "NetworkError";
  }
}

const OFFLINE_HINT = `无法连接后端 ${API_BASE}，请确认 FastAPI 已启动（uvicorn app.main:app --port 8000）`;

/** 把任意异常转成可直接展示的中文文案。 */
export function describeError(error: unknown): string {
  if (error instanceof ApiError) return `${error.detail}（HTTP ${error.status}）`;
  if (error instanceof NetworkError) return error.message;
  if (error instanceof DOMException && error.name === "AbortError") return "请求已取消";
  if (error instanceof Error) return error.message;
  return String(error);
}

async function readErrorDetail(response: Response): Promise<string> {
  try {
    const text = await response.text();
    if (!text) return response.statusText || "请求失败";
    try {
      const parsed: unknown = JSON.parse(text);
      if (parsed && typeof parsed === "object" && "detail" in parsed) {
        const detail = (parsed as { detail: unknown }).detail;
        if (typeof detail === "string") return detail;
        if (Array.isArray(detail)) {
          return detail
            .map((item) =>
              item && typeof item === "object" && "msg" in item
                ? String((item as { msg: unknown }).msg)
                : String(item)
            )
            .join("；");
        }
      }
      return text.slice(0, 300);
    } catch {
      return text.slice(0, 300);
    }
  } catch {
    return response.statusText || "请求失败";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      cache: "no-store",
      headers: {
        Accept: "application/json",
        ...(init?.headers ?? {}),
      },
    });
  } catch {
    throw new NetworkError(OFFLINE_HINT);
  }
  if (!response.ok) {
    throw new ApiError(response.status, await readErrorDetail(response));
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

function jsonRequest<T>(path: string, body: unknown, method: "POST" | "DELETE" = "POST"): Promise<T> {
  return request<T>(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

// ----------------------------------------------------------------- 接口
export const getHealth = () => request<Health>("/api/health");

export const listPapers = () => request<PaperMeta[]>("/api/papers");

export const getPaper = (paperId: string) => request<PaperMeta>(`/api/papers/${paperId}`);

export async function uploadPaper(file: File): Promise<PaperMeta> {
  const form = new FormData();
  form.append("file", file);
  return request<PaperMeta>("/api/papers", { method: "POST", body: form });
}

export const importLocal = () => request<PaperMeta[]>("/api/papers/import-local", { method: "POST" });

export const deletePaper = (paperId: string) =>
  request<{ deleted: string }>(`/api/papers/${paperId}`, { method: "DELETE" });

export const getPage = (paperId: string, page: number) =>
  request<PageInfo>(`/api/papers/${paperId}/pages/${page}`);

export const pageImageUrl = (paperId: string, page: number, dpi = 150) =>
  `${API_BASE}/api/papers/${paperId}/pages/${page}/image?dpi=${dpi}`;

/** 单块高清裁图：只返回 bbox 区域，默认 1200 DPI，保证 5× 放大仍清晰。 */
export const pageCropUrl = (paperId: string, page: number, bbox: number[], dpi = 1200) => {
  const [x0, y0, x1, y1] = bbox;
  const params = new URLSearchParams({
    x0: String(x0),
    y0: String(y0),
    x1: String(x1),
    y1: String(y1),
    dpi: String(dpi),
  });
  return `${API_BASE}/api/papers/${paperId}/pages/${page}/crop?${params.toString()}`;
};

export interface OnlinePaper {
  arxiv_id: string;
  title: string;
  authors: string[];
  year: number | null;
  abstract: string;
  pdf_url: string;
}

export interface OpenAlexReference {
  title: string;
  year: number | null;
  cited_by_count: number | null;
  doi: string;
}

export interface OpenAlexEnrichment {
  available: boolean;
  reason: string | null;
  doi: string | null;
  cited_by_count: number | null;
  referenced_works_count: number | null;
  top_references: OpenAlexReference[];
}

/** arXiv 在线检索（官方公开接口，无需 Key）。 */
export async function searchOnline(query: string, limit = 8): Promise<OnlinePaper[]> {
  const params = new URLSearchParams({ q: query, limit: String(limit) });
  return request<OnlinePaper[]>(`/api/online/search?${params.toString()}`);
}

/** 按 arXiv 编号下载全文并入库。 */
export async function importOnline(arxivId: string): Promise<PaperMeta> {
  return request<PaperMeta>(`/api/online/import?arxiv_id=${encodeURIComponent(arxivId)}`, {
    method: "POST",
  });
}

/** OpenAlex 外部引用扩充：被引数 + 高被引参考文献。 */
export async function getOpenAlex(paperId: string): Promise<OpenAlexEnrichment> {
  return request<OpenAlexEnrichment>(`/api/online/${paperId}/openalex`);
}

export const getReferences = (paperId: string) =>
  request<ReferencesResponse>(`/api/papers/${paperId}/references`);

export const translate = (paperId: string, pageFrom: number, pageTo: number, targetLang: TranslateLang = "zh") =>
  jsonRequest<TranslateResponse>(`/api/papers/${paperId}/translate`, {
    page_from: pageFrom,
    page_to: pageTo,
    target_lang: targetLang,
  });

export const getGraph = (paperIds: string[], metric = "pagerank") => {
  const params = new URLSearchParams();
  if (paperIds.length > 0) params.set("paper_ids", paperIds.join(","));
  params.set("metric", metric);
  return request<GraphResponse>(`/api/graph?${params.toString()}`);
};

export const dedupPapers = (paperIds: string[]) =>
  jsonRequest<DedupResponse>("/api/dedup", { paper_ids: paperIds });

export const futureWork = (paperIds: string[]) =>
  jsonRequest<FutureWorkResponse>("/api/future-work", { paper_ids: paperIds });

export const visualize = (paperId: string, target: "mermaid" | "tikz", blockId?: string) =>
  jsonRequest<VisualizeResponse>("/api/visualize", {
    paper_id: paperId,
    block_id: blockId,
    target,
  });

/** 逐句核验：把回答拆成论断，逐条返回原文支撑状态。 */
export const verifyAnswer = (answer: string, sources: Source[], maxClaims = 10) =>
  jsonRequest<VerifyResponse>("/api/verify", {
    answer,
    sources,
    max_claims: maxClaims,
  });

/**
 * 以 SSE 消费 Agent 对话流（POST，自解析事件流）。
 * 事件顺序：plan → step* → artifact* → sources → token* → final（异常时 error）。
 */
export async function streamChat(
  payload: ChatRequest,
  handlers: ChatHandlers,
  signal?: AbortSignal
): Promise<void> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}/api/chat/stream`, {
      method: "POST",
      cache: "no-store",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify(payload),
      signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new NetworkError(OFFLINE_HINT);
  }

  if (!response.ok) {
    throw new ApiError(response.status, await readErrorDetail(response));
  }

  await consumeSSE(response, (message) => {
    let parsed: unknown;
    try {
      parsed = JSON.parse(message.data);
    } catch {
      return;
    }
    switch (message.event) {
      case "plan":
        handlers.onPlan?.(parsed as ChatPlanEvent);
        break;
      case "step":
        handlers.onStep?.(parsed as ChatStepEvent);
        break;
      case "artifact":
        handlers.onArtifact?.(parsed as Artifact);
        break;
      case "sources": {
        const value = parsed as { sources?: Source[] };
        handlers.onSources?.(value.sources ?? []);
        break;
      }
      case "token": {
        const value = parsed as { text?: string };
        if (typeof value.text === "string") handlers.onToken?.(value.text);
        break;
      }
      case "final":
        handlers.onFinal?.(parsed as ChatFinalEvent);
        break;
      case "error": {
        const value = parsed as { message?: string };
        handlers.onError?.(value.message ?? "后端返回未知错误");
        break;
      }
      default:
        break;
    }
  });
}
