/** 主题与设计令牌读取（ECharts / Mermaid 这类 Canvas、SVG 渲染器无法直接用 CSS 变量）。 */

export type ThemeName = "dark" | "light";

export const THEME_STORAGE_KEY = "paperloom-theme";

/** 读取 :root 上的 CSS 变量，供图表渲染器使用。 */
export function cssVar(name: string, fallback = ""): string {
  if (typeof window === "undefined") return fallback;
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || fallback;
}

export function currentTheme(): ThemeName {
  if (typeof document === "undefined") return "dark";
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

export function applyTheme(theme: ThemeName): void {
  document.documentElement.dataset.theme = theme;
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // 隐私模式下写入失败不影响使用
  }
}
