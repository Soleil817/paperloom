/** 展示层格式化工具：保持数字、单位与日期在整站的一致性。 */

export function classNames(...values: Array<string | false | null | undefined>): string {
  return values.filter(Boolean).join(" ");
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

export function truncate(text: string, limit: number): string {
  if (text.length <= limit) return text;
  return `${text.slice(0, limit)}…`;
}

export function percent(value: number | null | undefined, digits = 0): string {
  if (typeof value !== "number" || Number.isNaN(value)) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

export function formatBytes(bytes: number): string {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  let size = bytes;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${size.toFixed(size >= 10 || unit === 0 ? 0 : 1)} ${units[unit]}`;
}

export function formatDate(value: string): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value.slice(0, 10);
  const y = date.getFullYear();
  const m = `${date.getMonth() + 1}`.padStart(2, "0");
  const d = `${date.getDate()}`.padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function formatLatency(ms: number): string {
  if (!ms) return "—";
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)}s` : `${Math.round(ms)}ms`;
}

/** PDF 坐标（pt，原点左上）→ 覆盖层百分比定位。 */
export function bboxToPercent(
  bbox: number[] | null | undefined,
  width: number,
  height: number
): { left: string; top: string; width: string; height: string } | null {
  if (!bbox || bbox.length < 4 || width <= 0 || height <= 0) return null;
  const [x0, y0, x1, y1] = bbox;
  const left = clamp((x0 / width) * 100, 0, 100);
  const top = clamp((y0 / height) * 100, 0, 100);
  const right = clamp((x1 / width) * 100, left, 100);
  const bottom = clamp((y1 / height) * 100, top, 100);
  return {
    left: `${left}%`,
    top: `${top}%`,
    width: `${Math.max(right - left, 0.4)}%`,
    height: `${Math.max(bottom - top, 0.4)}%`,
  };
}

export const BLOCK_LABEL: Record<string, string> = {
  heading: "标题",
  paragraph: "正文",
  abstract: "摘要",
  formula: "公式",
  table: "表格",
  figure: "图",
  caption: "图表题注",
  reference: "参考文献",
  page_number: "页码",
  footer: "页脚",
};

export function blockLabel(type: string): string {
  return BLOCK_LABEL[type] ?? type;
}
